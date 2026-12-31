"""A stand-in for bluetoothd that serves one scripted device on $DBUS_SYSTEM_BUS_ADDRESS.

Usage: fake_bluez.py SCENARIO_JSON LOG_FILE. Prints "ready" once org.bluez is owned and appends
each method call it receives to LOG_FILE.
"""

import json
import os
import random
import sys

from gi.repository import Gio, GLib

scenario = json.loads(sys.argv[1])
log = open(sys.argv[2], "a", buffering=1)

ADAPTER = "/org/bluez/hci0"
DEVICE = "/test/write_peripheral" if "writes" in scenario else ADAPTER + "/dev_C0_00_00_00_00_01"
SERVICE = DEVICE + "/service0001"
BASE = "-0000-1000-8000-00805f9b34fb"
XML = """<node>
<interface name="org.freedesktop.DBus.ObjectManager"><method name="GetManagedObjects">
  <arg type="a{oa{sa{sv}}}" direction="out"/></method></interface>
<interface name="org.bluez.GattCharacteristic1"><method name="ReadValue">
  <arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/></method>
  <method name="WriteValue"><arg type="ay" direction="in"/><arg type="a{sv}" direction="in"/></method>
  <method name="StartNotify"/><method name="StopNotify"/></interface>
</node>"""
values = [[1], [2], [3]] if "writes" in scenario else scenario.get("values", [[57]])
connected = scenario.get("connected", True)
resolved = "resolve_after_ms" not in scenario
reads = 0
link = 1  # Numbers the current connection. The "flap" scenario returns it as every value
# and as the characteristic's UUID, so a reader can tell which connection it attached to.


def objects():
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
                "Paired": v("b", True), "Connected": v("b", connected),
                "ServicesResolved": v("b", resolved),
                "UUIDs": v("as", ["0000180f" + BASE]), "RSSI": v("n", -40),
                "ManufacturerData": v("a{qv}", {0xFFFF: v("ay", [1, 2])}), "TxPower": v("n", 4)}},
        SERVICE: {"org.bluez.GattService1": {
            "UUID": v("s", "0000180f" + BASE), "Device": v("o", DEVICE), "Primary": v("b", True)}},
    }
    for i in range(len(values)):
        tree[f"{SERVICE}/char{i + 2:04x}"] = {"org.bluez.GattCharacteristic1": {
            "UUID": v("s", (f"0000{link:04x}" if scenario.get("flap") else "00002a19") + BASE), "Service": v("o", SERVICE), "Flags": v("as", ["read"])}}
        if "writes" in scenario:
            char = tree[f"{SERVICE}/char{i + 2:04x}"]["org.bluez.GattCharacteristic1"]
            modes = [["write", "write-without-response"], ["write"], ["write-without-response"]]
            char["Flags"] = v("as", ["read", *modes[i]])
            char["MTU"] = v("q", 64)
    return tree


held = []
# (client, path) pairs. As with BlueZ, a client can start each characteristic once, and link loss
# does not end what it started.
notifiers = set()
started = []
sequence = 0


def emit(path, interface, member, signature, *args):
    bus.emit_signal(None, path, interface, member, GLib.Variant(signature, args))


def changed(interface, name, value, path=DEVICE):
    emit(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "(sa{sv}as)",
         interface, {name: GLib.Variant("b", value)}, [])


def removed(path, interface):
    emit("/", "org.freedesktop.DBus.ObjectManager", "InterfacesRemoved", "(oas)", path, [interface])


def notify(path, value):
    emit(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "(sa{sv}as)",
         "org.bluez.GattCharacteristic1", {"Value": GLib.Variant("ay", value)}, [])
    return False


def stream():
    """Sends numbered values on the current connection. Each names its connection."""
    global sequence
    sequence += 1
    if connected:
        for path in {path for _, path in notifiers}:
            notify(path, [link >> 8, link & 255, sequence >> 8 & 255, sequence & 255])
    return True


def forget_client(_bus, client):
    notifiers.difference_update({pair for pair in notifiers if pair[0] == client})


def start_notify(sender, path, call):
    if scenario.get("kept_session") and not started:
        # As if BlueZ still held a session this client had failed to stop.
        notifiers.add((sender, path))
    started.append(path)
    if (sender, path) in notifiers:
        call.return_dbus_error("org.bluez.Error.InProgress", "already notifying")
        return
    if not connected:
        call.return_dbus_error("org.bluez.Error.NotConnected", "link is down")
        return
    notifiers.add((sender, path))
    Gio.bus_watch_name_on_connection(bus, sender, Gio.BusNameWatcherFlags.NONE, None, forget_client)
    if scenario.get("hang_notify"):
        held.append(call)
        return
    values = list(range(1, scenario.get("burst", 0) + 1))
    # The first value overtakes the reply, as can happen when the peripheral sends at once.
    for value in values[:1]:
        notify(path, [value])
    call.return_value(None)
    for value in values[1:]:
        notify(path, [value])
    for after_ms, value in scenario.get("later", []):
        GLib.timeout_add(after_ms, lambda value=value: (sender, path) in notifiers and notify(path, [value]))
    if scenario.get("dies_after_ms"):
        GLib.timeout_add(scenario["dies_after_ms"], act, "notify_off")
    for burst in range(scenario.get("flood", 0)):
        GLib.timeout_add(burst, lambda: [notify(path, [0]) for _ in range(400)] and False)
    if scenario.get("during_notify"):
        GLib.timeout_add(1000, act, scenario["during_notify"])


def act(event):
    """Announces one change the way BlueZ does. The object tree always ends up connected again."""
    if event == "link_loss":
        changed("org.bluez.Device1", "Connected", False)
        changed("org.bluez.Device1", "Connected", True)
    elif event == "le_link_loss":
        changed("org.bluez.Bearer.LE1", "Connected", False)
    elif event == "services_lost":
        changed("org.bluez.Device1", "ServicesResolved", False)
    elif event == "device_removed":
        removed(DEVICE, "org.bluez.Device1")
    elif event == "service_removed":
        removed(SERVICE, "org.bluez.GattService1")
    elif event == "restart":
        for flags in ("ReleaseName", "RequestName"):
            args = GLib.Variant("(s)", ("org.bluez",)) if flags == "ReleaseName" else GLib.Variant("(su)", ("org.bluez", 0))
            bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", flags, args, None, 0, -1, None)
    elif event == "notify_off":
        for _, path in notifiers:
            changed("org.bluez.GattCharacteristic1", "Notifying", False, path=path)
    elif event == "unrelated":
        changed("org.bluez.Device1", "Connected", False, path=DEVICE[:-1] + "2")
        changed("org.bluez.Bearer.BREDR1", "Connected", False)
        changed("org.bluez.Device1", "Trusted", False)
        removed(DEVICE + "/sep1", "org.bluez.MediaEndpoint1")
    return False


def flap():
    """Drops and restores the link forever, a few milliseconds apart."""
    global connected, link
    connected = not connected
    link += connected
    changed("org.bluez.Device1", "Connected", connected)
    GLib.timeout_add(random.randint(3, random.choice(scenario.get("up_ms", [30]))) if connected else random.randint(0, 3), flap)
    return False


def answer(call, index):
    if scenario.get("flap"):
        if connected:
            call.return_value(GLib.Variant("(ay)", ([link >> 8, link & 255],)))
        else:
            call.return_dbus_error("org.bluez.Error.NotConnected", "link is down")
    else:
        call.return_value(GLib.Variant("(ay)", (values[index],)))
    return False


def resolve():
    global resolved
    resolved = True
    changed("org.bluez.Device1", "ServicesResolved", True)
    return False


def count_rules(client):
    """How many match rules the bus holds for `client`. Leaked subscriptions show up here."""
    reply = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.Debug.Stats",
                          "GetConnectionStats", GLib.Variant("(s)", (client,)), None, 0, -1, None)
    return reply.unpack()[0]["MatchRules"]


def write_value(path, args, call):
    value, options = args.unpack()
    mode = options.get("type")
    if len(options) != 1 or mode not in ("request", "command"):
        call.return_dbus_error("org.bluez.Error.Failed", "expected an explicit write type")
        return
    log.write(f"write={path[-4:]}:{mode}:{bytes(value).hex()}\n")
    if scenario.get("error"):
        call.return_dbus_error(scenario["error"], "scripted failure")
        return
    # Accept the first write but withhold its reply until a second write is pending.
    if scenario.get("late") and held:
        held.pop().return_value(None)
        call.return_dbus_error("org.bluez.Error.InProgress", "second write")
        return
    values[int(path[-4:], 16) - 2] = value
    if scenario.get("late"):
        held.append(call)
        return
    if scenario.get("overlap") and not held:
        held.append(call)
        notify(path, value)
        return
    if scenario.get("during_write"):
        act(scenario["during_write"])
    call.return_value(None)


def on_call(_bus, sender, path, _interface, method, args, call):
    global reads
    reads += method == "ReadValue"
    log.write(method + "\n")
    if method == "GetManagedObjects":
        log.write(f"rules={count_rules(sender)}\nnotifiers={len(notifiers)}\n")
        call.return_value(GLib.Variant("(a{oa{sa{sv}}})", (objects(),)))
    elif method == "WriteValue":
        write_value(path, args, call)
    elif method == "StopNotify" and scenario.get("stop") == "unanswered":
        notifiers.discard((sender, path))
        held.append(call)
    elif method == "StopNotify" and scenario.get("stop") == "refused":
        call.return_dbus_error("org.bluez.Error.Failed", "scripted refusal")
        scenario["stop"] = None
    elif method == "StopNotify":
        if (sender, path) in notifiers:
            # A last value can be on its way when the client stops.
            if scenario.get("burst"):
                notify(path, [99])
            notifiers.remove((sender, path))
            call.return_value(None)
        else:
            call.return_dbus_error("org.bluez.Error.Failed", "No notify session started")
    elif scenario.get("error"):
        call.return_dbus_error(scenario["error"], "scripted failure")
    elif method == "StartNotify":
        start_notify(sender, path, call)
    elif scenario.get("hang") or path[-4:] == scenario.get("hang_at"):
        held.append(call)
        if scenario.get("during_read"):
            GLib.timeout_add(200, act, scenario["during_read"])
    elif scenario.get("crash"):
        os._exit(0)
    else:
        # Signals sent before the reply, as when a device reconnects while a read is queued.
        if reads == 2 and scenario.get("before_second_reply"):
            act(scenario["before_second_reply"])
        index = int(path[-4:], 16) - 2
        if scenario.get("flap"):
            GLib.timeout_add(random.randint(0, 4), answer, call, index)
        elif scenario.get("delays_ms"):
            GLib.timeout_add(scenario["delays_ms"][index], answer, call, index)
        else:
            answer(call, index)
        if reads == 1 and scenario.get("after_first_read"):
            act(scenario["after_first_read"])


bus = Gio.DBusConnection.new_for_address_sync(
    os.environ["DBUS_SYSTEM_BUS_ADDRESS"],
    Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
manager, characteristic = Gio.DBusNodeInfo.new_for_xml(XML).interfaces
bus.register_object("/", manager, on_call, None, None)
if not scenario.get("unexported"):
    for i in range(len(values)):
        bus.register_object(f"{SERVICE}/char{i + 2:04x}", characteristic, on_call, None, None)
Gio.bus_own_name_on_connection(bus, "org.bluez", Gio.BusNameOwnerFlags.NONE, lambda *_: print("ready", flush=True), None)
if not resolved:
    # Counted from startup, so the example is waiting by then.
    GLib.timeout_add(scenario["resolve_after_ms"], resolve)
if scenario.get("flap"):
    GLib.timeout_add(20, flap)
    GLib.timeout_add(2, stream)
GLib.MainLoop().run()
