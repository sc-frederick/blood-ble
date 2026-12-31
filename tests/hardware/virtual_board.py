"""The test board without a radio: a virtual peripheral for the real BlueZ.

It answers the same commands as peripheral.py. BlueZ's btvirt emulates two linked controllers. BlueZ
uses one as its adapter, and Bumble (Apache-2.0) runs the peripheral on the other. tests/bluez/run.sh
sets that up. A reset says goodbye to its peer here, unlike on the ESP32.
"""

import asyncio
import inspect
import struct
import threading
import time

from bumble import hci
from bumble.att import ATT_Error, Attribute, AttributeValue
from bumble.device import AdvertisingEventProperties, AdvertisingParameters, Device, DeviceConfiguration
from bumble.gatt import Characteristic, Descriptor, Service
from bumble.host import Host
from bumble.transport import open_transport

from board import Board, BoardError

RANDOM_ADDRESS = "C0:00:00:00:00:02"
TEST = "92A1{:04X}-F154-4916-8C7E-FCDFDD97F959"
PATTERN = bytes((i * 7 + (i >> 8)) & 0xFF for i in range(512))
ERROR_READ_ONLY, ERROR_AUTHORIZATION = 0x03, 0x08

P, A = Characteristic.Properties, Attribute.Permissions
READ, WRITE, COMMAND, NOTIFY, INDICATE = P.READ, P.WRITE, P.WRITE_WITHOUT_RESPONSE, P.NOTIFY, P.INDICATE
# Name, UUID, properties and starting value. A "/" marks a descriptor of the characteristic above it.
TEST_SERVICE = (
    ("value", TEST.format(0x10), READ | WRITE | COMMAND, b"hello"),
    ("write_only", TEST.format(0x11), WRITE | COMMAND, b""),
    ("pattern", TEST.format(0x12), READ, PATTERN),
    ("twin_a", TEST.format(0x13), READ, b"A"),
    ("twin_b", TEST.format(0x13), READ, b"B"),
    ("notify", TEST.format(0x14), READ | NOTIFY, b""),
    ("indicate", TEST.format(0x15), READ | INDICATE, b""),
    ("both", TEST.format(0x16), READ | NOTIFY | INDICATE, b""),
    ("denied", TEST.format(0x17), READ | WRITE, b""),
    ("encrypted", TEST.format(0x18), READ | WRITE, b"secret"),
    ("described", TEST.format(0x19), READ, b"described"),
    ("/description", "2901", READ, b"Test value"),
    ("/custom", TEST.format(0x1A), READ | WRITE, b"custom"),
)
BATTERY_SERVICE = (("battery", "2A19", READ | NOTIFY, b"\x57"),)
EXTRA_SERVICE = (("extra", TEST.format(0x21), READ, b"extra"),)


class VirtualBoard(Board):
    def __init__(self, controller, classic=False):
        self.events = []
        self._news = threading.Condition()
        self._lost = False
        self.classic = classic
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._device = self._classic_link = None
        self._radio = asyncio.Lock()  # One change to advertising at a time.
        self._run(self._start(controller))

    def close(self):
        self._run(self._transport.close())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)

    def reset(self, wait=True):
        self.events.clear()
        self._run(self._build())

    def set_classic(self, on):
        self.classic = on
        self._run(self._build())

    def connect_classic(self, address):
        async def run():
            self._classic_link = await self._device.connect_classic(hci.Address(address, hci.Address.PUBLIC_DEVICE_ADDRESS))
            self._classic_link.on("disconnection", lambda reason: setattr(self, "_classic_link", None))

        self._run(run())

    def has_classic_link(self):
        return self._classic_link is not None

    def send(self, cmd, timeout=10, **arguments):
        async def run():
            result = getattr(self, "_on_" + cmd)(**arguments)
            return (await result if inspect.isawaitable(result) else result) or {}

        try:
            return {"ok": True, **self._run(run(), timeout)}
        except Exception as error:
            raise BoardError(repr(error)) from error

    def _run(self, work, timeout=20):
        return asyncio.run_coroutine_threadsafe(work, self._loop).result(timeout)

    def _event(self, name, **fields):
        with self._news:
            self.events.append({"event": name, "at": time.monotonic(), **fields})
            self._news.notify_all()

    async def _start(self, controller):
        self._transport = await open_transport(f"hci-socket:{controller}")
        await self._build()

    async def _build(self, extra=False, random=False):
        """Starts from nothing, as the ESP32 does after a reset."""
        if self._device:
            await self._silence()
            await self._on_disconnect()
            if self._classic_link:
                await self._classic_link.disconnect()
        self._values, self._delays, self._errors, self._writes = {}, {}, {}, []
        self._characteristics = {}
        self._advertisement = self._connection = self._stream = None
        self._random, self._extra = random, extra
        self._set = None  # btvirt never answers a request to remove an advertising set, so there is one.
        host = Host(self._transport.source, self._transport.sink)
        config = DeviceConfiguration(name="Test board", address=hci.Address(RANDOM_ADDRESS), classic_enabled=self.classic)
        device = self._device = Device(config=config, host=host)
        services = [(TEST.format(1), TEST_SERVICE), ("180F", BATTERY_SERVICE)] + ([(TEST.format(0x20), EXTRA_SERVICE)] if extra else [])
        device.add_services([Service(uuid, self._rows(rows)) for uuid, rows in services])
        device.on("connection", self._connected)
        await device.power_on()
        self.address = RANDOM_ADDRESS if random else device.public_address.to_string(with_type_qualifier=False)

    def _rows(self, rows):
        found = []
        for name, uuid, properties, value in rows:
            name, descriptor = name.lstrip("/"), name[0] == "/"
            self._values[name] = value
            permissions = A.READABLE | (A.WRITEABLE if WRITE in properties or COMMAND in properties else A(0))
            if name == "encrypted":
                permissions |= A.READ_REQUIRES_ENCRYPTION | A.WRITE_REQUIRES_ENCRYPTION
            access = AttributeValue(read=self._reader(name), write=self._writer(name))
            if descriptor:
                found[-1][1].append(Descriptor(uuid, permissions, access))
            else:
                found.append(((name, uuid, properties, permissions, access), []))
        for (name, uuid, properties, permissions, access), descriptors in found:
            self._characteristics[name] = Characteristic(uuid, properties, permissions, access, descriptors)
        return [self._characteristics[item[0][0]] for item in found]

    def _reader(self, name):
        async def read(connection):
            await asyncio.sleep(self._delays.get(name, 0))
            error = ERROR_AUTHORIZATION if name == "denied" else self._errors.get(name)
            if error:
                raise ATT_Error(error)
            return self._values[name]
        return read

    def _writer(self, name):
        async def write(connection, value):
            if name in ("denied", "description"):
                raise ATT_Error(ERROR_AUTHORIZATION if name == "denied" else ERROR_READ_ONLY)
            self._values[name] = bytes(value)
            self._writes.append((name, bytes(value)))
            self._event("write", characteristic=name, size=len(value))
            await asyncio.sleep(self._delays.get(name, 0))
        return write

    def _connected(self, connection):
        if connection.transport != hci.PhysicalTransport.LE:
            return
        self._connection = connection
        self._event("connect")

        def gone(reason):
            self._connection = None
            self._event("disconnect")
            if self._advertisement:
                self._loop.create_task(self._advertise())

        connection.on("disconnection", gone)

    async def _advertise(self):
        async with self._radio:
            if not self._advertisement or self._connection:
                return
            data, response, connectable = self._advertisement
            parameters = AdvertisingParameters(
                AdvertisingEventProperties(is_connectable=connectable, is_scannable=True, is_legacy=True), 100, 100,
                own_address_type=hci.OwnAddressType.RANDOM if self._random else hci.OwnAddressType.PUBLIC)
            if self._set:
                await self._stop()
                await self._set.set_advertising_parameters(parameters)
                await self._set.set_advertising_data(data)
                await self._set.set_scan_response_data(response)
                await self._set.start()
            else:
                address = hci.Address(RANDOM_ADDRESS) if self._random else None
                self._set = await self._device.create_advertising_set(parameters, address, data, response)

    async def _stop(self):
        # A connection has already stopped it. If that came while it was starting, Bumble missed it, and
        # btvirt refuses to stop it again.
        if self._set and self._set.enabled:
            try:
                await self._set.stop()
            except hci.HCI_Error as error:
                if error.error_code != hci.HCI_COMMAND_DISALLOWED_ERROR:
                    raise
                self._set.enabled = False

    async def _silence(self):
        self._advertisement = None
        async with self._radio:
            await self._stop()

    def _on_info(self):
        return {"address": self.address, "connected": self._connection is not None}

    async def _on_advertise(self, on=True, name="Test board", services=(TEST.format(1),), manufacturer=None, service_data=None, interval_ms=100, connectable=True):
        await self._silence()
        if not on:
            return
        little = lambda text: bytes.fromhex(text.replace("-", ""))[::-1]
        fields = [(0x01, b"\x1a" if self.classic else b"\x06")]
        fields += [(0x03 if len(text) == 4 else 0x07, little(text)) for text in services]
        if manufacturer:
            fields.append((0xFF, struct.pack("<H", manufacturer[0]) + bytes.fromhex(manufacturer[1])))
        if service_data:
            fields.append((0x16 if len(service_data[0]) == 4 else 0x21, little(service_data[0]) + bytes.fromhex(service_data[1])))
        if name:
            fields.append((0x09, name.encode()))
        packets = [b"", b""]
        for kind, data in fields:
            field = bytes((len(data) + 1, kind)) + data
            packets[0 if len(packets[0]) + len(field) <= 31 else 1] += field
        self._advertisement = (*packets, connectable)
        await self._advertise()

    async def _on_disconnect(self):
        if self._connection:
            await self._connection.disconnect()

    def _on_notify(self, characteristic, count=1, interval_ms=0, size=4):
        self._begin(characteristic, count, interval_ms, size, False)

    def _on_indicate(self, characteristic, count=1, interval_ms=0, size=4):
        self._begin(characteristic, count, interval_ms, size, True)

    def _begin(self, name, count, interval, size, confirmed):
        if not self._connection:
            raise ValueError("not connected")
        self._stream = self._loop.create_task(self._send_values(name, count, interval / 1000, size, confirmed))

    async def _send_values(self, name, count, interval, size, confirmed):
        sent, start = 0, time.monotonic()
        while sent < count and (peer := self._connection):
            value = struct.pack("<I", sent) + bytes((sent + i) & 0xFF for i in range(4, size))
            try:
                if confirmed:
                    await self._device.indicate_subscriber(peer, self._characteristics[name], value, force=True)
                    self._event("confirmed", characteristic=name, status=0)
                else:
                    await self._device.notify_subscriber(peer, self._characteristics[name], value, force=True)
            except Exception:
                break
            sent += 1
            await asyncio.sleep(interval)
        self._event("sent", characteristic=name, count=sent, complete=sent == count, ms=int((time.monotonic() - start) * 1000))

    async def _on_set(self, characteristic, hex, update=False):
        self._values[characteristic] = bytes.fromhex(hex)
        if update:
            await self._device.notify_subscribers(self._characteristics[characteristic], self._values[characteristic])

    def _on_writes(self):
        taken, self._writes = self._writes, []
        return {"writes": [{"characteristic": name, "hex": value.hex()} for name, value in taken]}

    def _on_behave(self, characteristic, delay_ms=0, read_error=0):
        self._delays[characteristic], self._errors[characteristic] = delay_ms / 1000, read_error

    def _on_mtu(self, mtu):
        self._device.gatt_server.max_mtu = mtu

    async def _on_address(self, random=False):
        await self._build(random=random)
        return {"address": self.address}

    async def _on_table(self, extra=False):
        await self._build(extra=extra, random=self._random)
