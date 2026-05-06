import datetime
import logging
import shlex
import signal
import subprocess

import psutil


logger = logging.getLogger()


class Service(object):

    def __init__(self, name, config):
        self.name = name
        self.config = config
        self.process = None
        self.dead_since = None
        self.was_killed = False

    def tend(self):
        returncode = self.get_returncode()
        if returncode is not None:
            logger.info(
                "[locald] service {} pid {} exited with {}"
                .format(self.name, self.process.pid, returncode)
            )

            if self.process is not None:

                file_handles = [
                    self.process.stdout,
                    self.process.stderr,
                ]

                for file_handle in file_handles:
                    if hasattr(file_handle, "close"):
                        try:
                            file_handle.close()
                        except:
                            pass

            self.process = None
            if not self.was_killed:
                self.dead_since = datetime.datetime.now()
        else:
            if self.dead_since:
                restart = self.config["service"].get("restart", "never")
                if restart == "always":

                    restart_seconds = int(self.config["service"].get("restart_seconds", "0"))

                    restart_time = (
                        self.dead_since
                        + datetime.timedelta(seconds=restart_seconds)
                    )

                    if datetime.datetime.now() >= restart_time:
                        self.start()

        return returncode

    def start(self):
        if self.process is not None:
            logger.info(
                "[locald] service {} is already running, not starting"
                .format(self.name)
            )
            return

        logger.info(
            "[locald] going to start service {}"
            .format(self.name)
        )

        popen_args = {}
        if self.config["service"].get("log_path"):
            log_fp = open(self.config["service"]["log_path"], "ab+", buffering=0)
            popen_args = {
                "stdout": log_fp,
                "stderr": subprocess.STDOUT,
            }

        args = shlex.split(self.config["service"]["command"])
        self.process = subprocess.Popen(
            args,
            **popen_args,
        )
        self.dead_since = None
        self.was_killed = False

    def get_returncode(self):
        if self.process is None:
            return None

        return self.process.poll()

    def kill(self, timeout=5):
        if self.process is None:
            return

        try:
            parent = psutil.Process(self.process.pid)
        except psutil.NoSuchProcess:
            # Process already exited
            self.was_killed = True
            return

        to_kill = parent.children(recursive=True)
        to_kill.append(parent)

        # First, try SIGTERM for graceful shutdown
        logger.info(
            "[locald] sending SIGTERM to service {} (pid {})"
            .format(self.name, self.process.pid)
        )
        for p in to_kill:
            try:
                p.send_signal(signal.SIGTERM)
            except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
                if isinstance(e, psutil.AccessDenied):
                    logger.warning(
                        "[locald] access denied when sending SIGTERM to process {}"
                        .format(p.pid)
                    )

        # Wait for processes to terminate gracefully
        gone, alive = psutil.wait_procs(to_kill, timeout=timeout)
        
        # If any processes are still alive, send SIGKILL
        if alive:
            logger.info(
                "[locald] sending SIGKILL to service {} (pid {}) - graceful shutdown timed out ({} terminated, {} still alive)"
                .format(self.name, self.process.pid, len(gone), len(alive))
            )
            for p in alive:
                try:
                    p.send_signal(signal.SIGKILL)
                except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
                    if isinstance(e, psutil.AccessDenied):
                        logger.warning(
                            "[locald] access denied when sending SIGKILL to process {}"
                            .format(p.pid)
                        )
        else:
            logger.info(
                "[locald] service {} (pid {}) terminated gracefully ({} processes)"
                .format(self.name, self.process.pid, len(gone))
            )

        self.was_killed = True

    def is_running(self):
        if self.process is None:
            return False

        return self.get_returncode() is None

    def restart(self):
        self.kill()
        self.tend()
        self.start()
