"""A run and all its helpers share one acquisition on the authority loop."""

import asyncio

from deerflow.agent_instances.contract import ResidentBusy, ResidentFilesFull, ResidentRunLimit, ResidentUnavailable
from deerflow.agent_instances.resident_preparation import acquire_resident
from deerflow.sandbox.acquisition_stop import stoppable_acquisition
from deerflow.sandbox.exceptions import SandboxCapacityExceededError, SandboxRuntimeError
from deerflow.utils.file_io import await_drained


class SetupError(SandboxRuntimeError):
    """Safe tool text, independent of the admission refusal envelope."""


class FirstTool:
    def __init__(self, environment, residents, capture, app_config, run_id):
        self.environment = environment
        self.residents = residents
        self.capture = capture
        self.app_config = app_config
        self.run_id = run_id
        self.sandbox = None
        self.pending = None
        self.waiters = set()
        self.stop = None
        self.closed = False

    async def _start(self):
        try:
            client = await acquire_resident(self.environment.execution, self.environment, self.residents, baseline_provider=self.residents.provider, app_config=self.app_config, capture=self.capture, run_id=self.run_id)
        except ResidentBusy as exc:
            if isinstance(exc.__cause__, SandboxCapacityExceededError):
                raise exc.__cause__ from None
            raise SetupError("There is no room to run this tool. Try again shortly.") from None
        except ResidentRunLimit:
            raise SetupError("The synth is busy with other work. Try again shortly.") from None
        except ResidentFilesFull:
            raise SetupError("The synth's files are full. Free some space before trying again.") from None
        except ResidentUnavailable:
            raise SetupError("The sandbox could not start. Try again shortly.") from None
        self.sandbox = client.sandbox

    async def _join(self):
        # The last caller already sent Stop. Let that attempt settle before
        # a later caller chooses between reuse and a new start.
        while self.pending is not None and not self.pending.done() and not self.waiters:
            await asyncio.wait({self.pending})
        if self.closed:
            raise SetupError("This reply has ended.")
        if self.sandbox is not None:
            return self.sandbox.id
        if self.pending is None or self.pending.done():
            with stoppable_acquisition() as stop:
                self.stop = stop
                self.pending = asyncio.create_task(self._start())
                self.waiters = set()
        pending = self.pending
        waiters = self.waiters
        caller = asyncio.current_task()
        waiters.add(caller)
        try:
            await asyncio.shield(pending)
        finally:
            waiters.discard(caller)
            if not waiters and self.pending is pending:
                if not pending.done():
                    self.stop_wait()
                    await await_drained(asyncio.wait({pending}))
                if not pending.cancelled():
                    pending.exception()
                if self.pending is pending:
                    self.pending = self.stop = None
        return self.sandbox.id

    def stop_wait(self):
        if self.stop is not None:
            self.stop()

    async def finish(self):
        self.closed = True
        if self.pending is not None:
            self.stop_wait()
            await asyncio.wait({self.pending})

    async def acquire(self):
        if asyncio.get_running_loop() is self.residents.loop:
            return await self._join()
        # Only the owner loop touches this call's task. Cancelling the
        # concurrent future directly would return before cleanup finishes.
        caller = None
        cancelled = False

        async def join():
            nonlocal caller
            if cancelled:
                raise asyncio.CancelledError
            caller = asyncio.current_task()
            return await self._join()

        def leave():
            nonlocal cancelled
            cancelled = True
            if caller is not None:
                caller.cancel()

        future = asyncio.run_coroutine_threadsafe(join(), self.residents.loop)
        return await await_drained(asyncio.wrap_future(future), on_cancel=lambda: self.residents.loop.call_soon_threadsafe(leave))

    def acquire_sync(self):
        return asyncio.run_coroutine_threadsafe(self._join(), self.residents.loop).result()


def is_capture_path(path):
    provider = deferred_provider()
    return provider is not None and provider.binding.capture is not None and path.startswith(provider.app_config.skills.container_path + "/")


def captured_file(path):
    provider = deferred_provider()
    binding = provider.binding
    root = provider.app_config.skills.container_path + "/"
    relative = path[len(root) :]
    for name, content in binding.capture.files:
        if name == relative:
            return content
    raise FileNotFoundError(path)


def deferred_provider():
    from deerflow.agent_instances.runtime import current_environment

    environment = current_environment()
    if environment is not None and getattr(environment.provider, "binding", None) is not None:
        return environment.provider
    return None
