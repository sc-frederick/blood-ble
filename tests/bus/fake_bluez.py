"""A stand-in for bluetoothd that serves one scripted device on $DBUS_SYSTEM_BUS_ADDRESS.

Usage: fake_bluez.py SCENARIO_JSON LOG_FILE. Prints "ready" once org.bluez is owned and appends
each method call it receives to LOG_FILE.
"""

import json
import os
import sys

from gi.repository import Gio, GLib

scenario = json.loads(sys.argv[1])
log = open(sys.argv[2], "a", buffering=1)

ADAPTER = "/org/bluez/hci0"
DEVICE = ADAPTER + "/dev_C0_00_00_00_00_01"
SERVICE = DEVICE + "/service0001"
BASE = "-0000-1000-8000-00805f9b34fb"
XML = """<node>
<interface name="org.freedesktop.DBus.ObjectManager"><method name="GetManagedObjects">
  <arg type="a{oa{sa{sv}}}" direction="out"/></method></interface>
<interface name="org.bluez.GattCharacteristic1"><method name="ReadValue">
  <arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/></method></interface>
</node>"""
values = scenario.get("values", [[57]])
polls = 0


def objects():
    global polls
    polls += 1
    v = GLib.Variant
    tree = {
        ADAPTER: {"org.bluez.Adapter1": {
            "Address": v("s", "02:00:00:00:00:01"), "Alias": v("s", "Fake"), "Powered": v("b", True)}},
        DEVICE: {
            # Interfaces and types the library does not know must be skipped cleanly.
            "org.example.Unknown1": {},
            "org.bluez.Device1": {
                "Adapter": v("o", ADAPTER), "Address": v("s", "C0:00:00:00:00:01"),
                "AddressType": v("s", "random"), "Alias": v("s", "Sensor \u00e9"),
                "Paired": v("b", True), "Connected": v("b", scenario.get("connected", True)),
                "ServicesResolved": v("b", polls > scenario.get("polls_until_resolved", 0)),
                "UUIDs": v("as", ["0000180f" + BASE]), "RSSI": v("n", -40),
                "ManufacturerData": v("a{qv}", {0xFFFF: v("ay", [1, 2])}), "TxPower": v("n", 4)}},
        SERVICE: {"org.bluez.GattService1": {
            "UUID": v("s", "0000180f" + BASE), "Device": v("o", DEVICE), "Primary": v("b", True)}},
    }
    for i in range(len(values)):
        tree[f"{SERVICE}/char{i + 2:04x}"] = {"org.bluez.GattCharacteristic1": {
            "UUID": v("s", "00002a19" + BASE), "Service": v("o", SERVICE), "Flags": v("as", ["read"])}}
    return tree


held = []


def on_call(_bus, _sender, path, _interface, method, _args, call):
    log.write(method + "\n")
    if method == "GetManagedObjects":
        call.return_value(GLib.Variant("(a{oa{sa{sv}}})", (objects(),)))
    elif scenario.get("error"):
        call.return_dbus_error(scenario["error"], "scripted failure")
    elif scenario.get("hang"):
        held.append(call)
    elif scenario.get("crash"):
        os._exit(0)
    else:
        call.return_value(GLib.Variant("(ay)", (values[int(path[-4:], 16) - 2],)))


bus = Gio.DBusConnection.new_for_address_sync(
    os.environ["DBUS_SYSTEM_BUS_ADDRESS"],
    Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
manager, characteristic = Gio.DBusNodeInfo.new_for_xml(XML).interfaces
bus.register_object("/", manager, on_call, None, None)
if not scenario.get("unexported"):
    for i in range(len(values)):
        bus.register_object(f"{SERVICE}/char{i + 2:04x}", characteristic, on_call, None, None)
Gio.bus_own_name_on_connection(bus, "org.bluez", Gio.BusNameOwnerFlags.NONE, lambda *_: print("ready", flush=True), None)
GLib.MainLoop().run()
