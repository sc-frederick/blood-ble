#!/usr/bin/env python3
"""Drives the test board over USB serial. Needs pyserial.

Usage: board.py install | info | send '{"cmd": "advertise"}'
"""

import hashlib
import json
import os
import sys
import threading
import time

import serial
from serial.tools import list_ports

USB_VENDOR = 0x303A  # Espressif
FIRMWARE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "peripheral.py")


class BoardError(Exception):
    pass


def find_port():
    ports = [port.device for port in list_ports.comports() if port.vid == USB_VENDOR]
    if len(ports) != 1:
        raise BoardError(f"expected one USB device with vendor id {USB_VENDOR:04x}, found {len(ports)}")
    return ports[0]


class Board:
    """The test board, running the current firmware. `address` is its Bluetooth address.

    A thread reads the port all the time, because the board drops output that nobody collects.
    Events gather in `events`, each with the time it arrived as "at".
    """

    def __init__(self, install=False):
        self.events = []
        self._replies = {}
        self._news = threading.Condition()  # Guards `events`, `_replies` and `_lost`.
        self._id = 0
        self._open()
        try:
            self.installed = self.install(install)
            self.identify()
        except BaseException:
            self.close()
            raise

    def identify(self):
        info = self.send("info")
        self.address = info["address"]
        self.address_type = info["address_type"]

    def close(self):
        self._stop_reading()
        self._serial.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _open(self):
        try:
            self._serial = serial.Serial(find_port(), 115200, timeout=0.05, write_timeout=5, exclusive=True)
        except OSError as error:
            raise BoardError(f"cannot open the board's port: {error}") from error
        self._start_reading()

    def _start_reading(self):
        self._lost = False
        self._stopping = False
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _stop_reading(self):
        self._stopping = True
        self._reader.join()

    def _read(self):
        data = b""
        while not self._stopping:
            try:
                data += self._serial.read(self._serial.in_waiting or 1)
            except OSError:
                with self._news:
                    self._lost = True
                    self._news.notify_all()
                return
            *lines, data = data.split(b"\n")
            for line in lines:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue  # Boot messages and the prompt.
                if not isinstance(message, dict):
                    continue
                with self._news:
                    if "event" in message:
                        self.events.append({**message, "at": time.monotonic()})
                    elif "ok" in message:
                        self._replies[message["id"]] = message
                    self._news.notify_all()

    def _wait(self, condition, what, timeout):
        """Returns the first true result of `condition`. Call with `_news` held."""
        result = self._news.wait_for(lambda: condition() or self._lost, timeout)
        if not result or result is True:
            raise BoardError(f"lost the board waiting for {what}" if self._lost else f"no {what} in {timeout} s")
        return result

    def install(self, new=False):
        """Copies the firmware to the board if it has a different version. Returns whether it did.

        Many products have the same USB vendor id. So without `new`, this refuses a device that does
        not already run some version of the firmware.
        """
        with open(FIRMWARE, "rb") as file:
            source = file.read()
        try:
            if self.send("info", timeout=2)["sha256"] == hashlib.sha256(source).hexdigest():
                return False
        except (BoardError, KeyError):
            if not new:
                raise BoardError("the USB device does not answer like the test board. If it is the board, run: board.py install") from None
        self.reset(wait=False)  # So that a stuck board can be updated too.
        time.sleep(1)
        self._stop_reading()
        self._serial.write(b"\r\x03\x03\x01")  # Interrupt twice, then ask for the raw REPL.
        self._until(b"raw REPL; CTRL-B to exit\r\n>")
        self._run("f = open('main.py', 'wb')")
        for start in range(0, len(source), 512):
            self._run(f"f.write({source[start:start + 512]!r})")
        self._run("f.close()")
        self._start_reading()
        self.reset()
        return True

    def _until(self, end, timeout=5):
        deadline = time.monotonic() + timeout
        data = b""
        while not data.endswith(end):
            if time.monotonic() > deadline:
                raise BoardError(f"no MicroPython prompt, got {data[-200:]!r}")
            data += self._serial.read(1)
        return data

    def _run(self, code):
        """The raw REPL answers "OK", the output, 4, any traceback, 4 and a new prompt."""
        self._serial.write(code.encode() + b"\x04")
        reply = self._until(b"\x04>")
        if reply.split(b"\x04")[1]:
            raise BoardError(reply.decode(errors="replace"))

    def send(self, cmd, timeout=5, **arguments):
        self._id += 1
        id = self._id
        try:
            self._serial.write(json.dumps({"id": id, "cmd": cmd, **arguments}).encode() + b"\n")
        except OSError as error:
            raise BoardError(f"cannot send {cmd}: {error}") from error
        with self._news:
            reply = self._wait(lambda: self._replies.pop(id, None), f"answer to {cmd}", timeout)
        if not reply["ok"]:
            raise BoardError(reply["error"])
        return reply

    def wait_event(self, name, timeout=5, **fields):
        """Removes and returns the first event with this name and these fields. Earlier events stay."""
        wanted = {"event": name, **fields}

        def take():
            for i, event in enumerate(self.events):
                if wanted.items() <= event.items():
                    return self.events.pop(i)

        with self._news:
            return self._wait(take, f"{name} event", timeout)

    def reset(self, wait=True):
        """Restarts the chip through USB, which works even when the firmware is stuck.

        A connected peer gets no goodbye. The board then stays off the air until it is told to
        advertise, so to a peer this looks like going out of range.
        """
        self.events.clear()
        self._serial.dtr = False
        self._serial.rts = True
        time.sleep(0.05)
        self._serial.rts = False
        if wait:
            self.wait_event("ready")
            self.identify()  # The board is back to its own address.


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "send":
        command = json.loads(sys.argv[2])
        with Board() as board:
            print(json.dumps(board.send(**command)))
            time.sleep(0.2)
            for event in board.events:
                print(json.dumps(event))
    elif sys.argv[1:] in (["install"], ["info"]):
        with Board(install=sys.argv[1] == "install") as board:
            if sys.argv[1] == "install":
                print("installed" if board.installed else "already current")
            else:
                print(json.dumps(board.send("info"), indent=2))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main()
    except BoardError as error:
        sys.exit(f"board: {error}")
