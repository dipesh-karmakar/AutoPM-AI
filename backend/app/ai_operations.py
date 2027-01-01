"""Track and cancel local AI requests in the current backend process."""

import asyncio
import contextvars
import logging
import threading
import time
import uuid
from contextlib import contextmanager

import httpx

from app.ollama_service import model_name, unload_model


logger = logging.getLogger(__name__)
_current_operation = contextvars.ContextVar("ai_operation", default=None)
_parallel_abort = contextvars.ContextVar("ai_parallel_abort", default=None)
_registry_lock = threading.RLock()
_operations = {}
_unloading = set()


class OperationCancelled(Exception):
    pass


class OperationError(Exception):
    pass


class ParallelRequestAborted(Exception):
    pass


class Operation:
    def __init__(self, project_id, subject, model):
        self.id = str(uuid.uuid4())
        self.project_id = project_id
        self.subject = subject
        self.model = model
        self.created = time.monotonic()
        self.lock = threading.RLock()
        self.started = False
        self.finished = False
        self.cancelled = False
        self.cancel_http = set()

    def check(self):
        with self.lock:
            if self.cancelled:
                raise OperationCancelled()

    def cancel(self):
        with self.lock:
            if self.finished:
                raise OperationError("This request has already finished.")
            self.cancelled = True
            for cancel_request in tuple(self.cancel_http):
                cancel_request()

    @contextmanager
    def commit_guard(self):
        with self.lock:
            self.check()
            yield
            self.finished = True


def register(project_id, subject, model):
    with _registry_lock:
        now = time.monotonic()
        expired = [key for key, op in _operations.items() if not op.started and now - op.created > 300]
        for key in expired:
            del _operations[key]
        if model_name(model) in _unloading:
            raise OperationError("The selected model is still unloading. Try again shortly.")
        operation = Operation(project_id, subject, model)
        _operations[operation.id] = operation
        return operation


def begin(operation_id, project_id, subject, model):
    with _registry_lock:
        operation = _operations.get(operation_id)
        if operation is None or operation.project_id != project_id or operation.subject != subject:
            raise OperationError("AI operation not found.")
        if operation.model != model:
            raise OperationError("The AI operation model does not match the request.")
        if operation.started:
            raise OperationError("This AI operation has already started.")
        operation.started = True
        return operation


def cancel(operation_id, project_id, subject):
    with _registry_lock:
        operation = _operations.get(operation_id)
        if operation is None or operation.project_id != project_id or operation.subject != subject:
            raise OperationError("AI operation not found.")
        operation.cancel()


def is_active(operation_id):
    with _registry_lock:
        return operation_id in _operations


def release(operation):
    with _registry_lock:
        _operations.pop(operation.id, None)


def finish_cancelled(operation):
    if operation.model.startswith("online/"):
        release(operation)
        return "Stopped. The provider may still process or charge for the request."
    with _registry_lock:
        other_requests = any(
            item is not operation and model_name(item.model) == model_name(operation.model)
            for item in _operations.values()
        )
        _operations.pop(operation.id, None)
        model_key = model_name(operation.model)
        if other_requests or model_key in _unloading:
            return "Stopped. The model remains loaded because another request is using it."
        _unloading.add(model_key)
    try:
        unload_model(operation.model)
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("Stopped AI request but could not unload model: %s", error)
        return "Stopped, but the model could not be unloaded. Check Ollama and try again."
    finally:
        with _registry_lock:
            _unloading.remove(model_key)
    return "Stopped and unloaded the model."


@contextmanager
def activate(operation):
    token = _current_operation.set(operation)
    try:
        operation.check()
        yield
    finally:
        _current_operation.reset(token)


def check_cancelled():
    operation = _current_operation.get()
    if operation is not None:
        operation.check()


def parallel_operation():
    return _current_operation.get()


@contextmanager
def parallel_abort(event):
    token = _parallel_abort.set(event)
    try:
        yield
    finally:
        _parallel_abort.reset(token)


def abort_parallel(operation, event):
    with operation.lock:
        event.set()
        for cancel_request in tuple(operation.cancel_http):
            cancel_request()


def post(url, **kwargs):
    if _current_operation.get() is None:
        return httpx.post(url, **kwargs)

    async def request():
        async with httpx.AsyncClient(
            timeout=kwargs.pop("timeout", None), trust_env=kwargs.pop("trust_env", True)
        ) as client:
            return await client.post(url, **kwargs)

    return run_cancellable(request)


def run_cancellable(make_request):
    """Run a coroutine that the active operation's Stop button can cancel."""
    operation = _current_operation.get()
    if operation is None:
        return asyncio.run(make_request())
    abort_event = _parallel_abort.get()

    async def request():
        loop = asyncio.get_running_loop()
        with operation.lock:
            operation.check()
            if abort_event is not None and abort_event.is_set():
                raise ParallelRequestAborted()
            task = asyncio.create_task(make_request())
            cancel_request = lambda: loop.call_soon_threadsafe(task.cancel)
            operation.cancel_http.add(cancel_request)
        try:
            try:
                response = await task
            except asyncio.CancelledError as error:
                operation.check()
                if abort_event is not None and abort_event.is_set():
                    raise ParallelRequestAborted() from error
                raise error
            operation.check()
            return response
        finally:
            with operation.lock:
                operation.cancel_http.discard(cancel_request)

    return asyncio.run(request())
