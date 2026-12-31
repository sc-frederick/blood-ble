"""A stand-in for bluetoothd that serves one scripted device on $DBUS_SYSTEM_BUS_ADDRESS.

Usage: fake_bluez.py SCENARIO_JSON LOG_FILE. Prints "ready" once org.bluez is owned and appends
each method call it receives to LOG_FILE.
"""

import json
import os
import random
import sys
import time

from gi.repository import Gio, GLib

scenario = json.loads(sys.argv[1])
log = open(sys.argv[2], "a", buffering=1)

ADAPTER = "/org/bluez/hci0"
DEVICE = "/test/write_peripheral" if "writes" in scenario else ADAPTER + "/dev_C0_00_00_00_00_01"
SERVICE = DEVICE + "/service0001"
OTHER = ADAPTER + "/dev_C0_00_00_00_00_09"
BASE = "-0000-1000-8000-00805f9b34fb"
XML = """<node>
<interface name="org.freedesktop.DBus.ObjectManager"><method name="GetManagedObjects">
  <arg type="a{oa{sa{sv}}}" direction="out"/></method></interface>
<interface name="org.bluez.GattCharacteristic1"><method name="ReadValue">
  <arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/></method>
  <method name="WriteValue"><arg type="ay" direction="in"/><arg type="a{sv}" direction="in"/></method>
  <method name="StartNotify"/><method name="StopNotify"/></interface>
<interface name="org.bluez.GattDescriptor1"><method name="ReadValue">
  <arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/></method>
  <method name="WriteValue"><arg type="ay" direction="in"/><arg type="a{sv}" direction="in"/></method></interface>
<interface name="org.bluez.Device1"><method name="Connect"/><method name="Disconnect"/></interface>
<interface name="org.bluez.Bearer.LE1"><method name="Connect"/><method name="Disconnect"/></interface>
<interface name="org.bluez.Adapter1"><method name="SetDiscoveryFilter"><arg type="a{sv}" direction="in"/></method>
  <method name="StartDiscovery"/><method name="StopDiscovery"/></interface>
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
                "AddressType": v("s", "public" if scenario.get("classic") else "random"), "Alias": v("s", "Sensor \u00e9"),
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
    if scenario.get("bearer"):
        tree[DEVICE]["org.bluez.Bearer.LE1"] = {"Connected": v("b", connected)}
        if scenario.get("bearer_empty"):
            # BlueZ 5.85 lists the interface but hides what it calls experimental, which is all of it.
            tree[DEVICE]["org.bluez.Bearer.LE1"] = {}
        elif not scenario.get("bearer_silent"):
            tree[DEVICE]["org.bluez.Bearer.LE1"]["Connectable"] = v("b", True)
    if scenario.get("classic"):
        tree[DEVICE]["org.bluez.Bearer.BREDR1"] = {"Connected": v("b", True)}
    if scenario.get("other"):
        tree[OTHER] = {"org.bluez.Device1": {**tree[DEVICE]["org.bluez.Device1"], "Address": v("s", "C0:00:00:00:00:09"), "Connected": v("b", True)}}
        tree[OTHER + "/service0001"] = {"org.bluez.GattService1": {**tree[SERVICE]["org.bluez.GattService1"], "Device": v("o", OTHER)}}
        tree[OTHER + "/service0001/char0002"] = {"org.bluez.GattCharacteristic1": {
            **tree[SERVICE + "/char0002"]["org.bluez.GattCharacteristic1"], "Service": v("o", OTHER + "/service0001")}}
    for i, value in enumerate(scenario.get("descriptors", [])):
        # The last one belongs to the second characteristic.
        parent = "char0003" if i and i + 1 == len(scenario["descriptors"]) else "char0002"
        tree[f"{SERVICE}/{parent}/desc{i + 0x10:04x}"] = {"org.bluez.GattDescriptor1": {
            "UUID": v("s", "00002901" + BASE), "Characteristic": v("o", f"{SERVICE}/{parent}")}}
    for name in nearby:
        tree[f"{ADAPTER}/dev_C0_00_00_00_00_{name}"] = nearby_object(name)
    return tree


def nearby_object(name):
    v = GLib.Variant
    types = {"Name": "s", "RSSI": "n", "TxPower": "n", "UUIDs": "as", "Broken": "s"}
    device = {"Adapter": v("o", ADAPTER), "Address": v("s", "C0:00:00:00:00:" + name), "Alias": v("s", "C0-00-00-00-00-" + name),
              "Connected": v("b", False), "Paired": v("b", False)}
    for key, value in nearby[name].items():
        if key == "Broken":
            device["RSSI"] = v("s", "strong")
        elif key == "ManufacturerData":
            # A value that is not bytes must be left out without losing the rest.
            device[key] = v("a{qv}", {**{int(company): v("ay", data) for company, data in value.items()}, 1: v("s", "odd")})
        elif key == "ServiceData":
            device[key] = v("a{sv}", {uuid + BASE: v("ay", data) for uuid, data in value.items()})
        elif key != "classic":
            device[key] = v(types[key], [uuid + BASE for uuid in value] if key == "UUIDs" else value)
    found = {"org.bluez.Device1": device}
    if nearby[name].get("classic"):
        found["org.bluez.Bearer.BREDR1"] = {"Connected": v("b", False)}
    return found


held = []
# The connection of a program that forges signals, once one is needed.
forger = None
# The client that made the last call.
client = None
# Devices that scan events have added, by the last byte of their address.
nearby = {}
scanners = set()
# Clients whose StartDiscovery is unanswered.
starting = set()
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


def forge(client, path, member_interface, member, signature, *args):
    """Sends `client` a signal from a connection that is not BlueZ, as any program on the bus can."""
    global forger
    if not forger:
        forger = Gio.DBusConnection.new_for_address_sync(
            os.environ["DBUS_SYSTEM_BUS_ADDRESS"],
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
    forger.emit_signal(client, path, member_interface, member, GLib.Variant(signature, args))
    # Once the bus has answered this, it has passed the signal on.
    forger.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetId", None, None, 0, -1, None)


def forge_loss(client):
    down = {"Connected": GLib.Variant("b", False)}
    properties = "org.freedesktop.DBus.Properties"
    forge(client, "/x", properties, "PropertiesChanged", "(i)", 1)  # Not decodable.
    forge(client, DEVICE, properties, "PropertiesChanged", "(sa{sv}as)", "org.bluez.Device1", down, [])
    forge(client, "/", "org.freedesktop.DBus.ObjectManager", "InterfacesRemoved", "(oas)", DEVICE, ["org.bluez.Device1"])
    forge(client, "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameOwnerChanged", "(sss)", "org.bluez", ":1.0", "")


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
    scanners.discard(client)
    starting.discard(client)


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
    if scenario.get("forge_value"):
        forge(sender, path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "(sa{sv}as)",
              "org.bluez.GattCharacteristic1", {"Value": GLib.Variant("ay", [66])}, [])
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
    if scenario.get("flood_ms"):
        # For a set time, not a set number, because a slow machine would answer nothing else until it had sent them all.
        end = time.monotonic() + scenario["flood_ms"] / 1000
        GLib.timeout_add(1, lambda: [notify(path, [0]) for _ in range(100)] and time.monotonic() < end)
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
    elif event == "forged":
        forge_loss(client)
    elif event == "backlog":
        for level in range(3000):
            emit(DEVICE, "org.freedesktop.DBus.Properties", "PropertiesChanged", "(sa{sv}as)", "org.bluez.Device1", {"RSSI": GLib.Variant("n", -level % 100)}, [])
        act("link_loss")
        # Once the bus has answered this, it holds all of the above. Closing the output tells the probe.
        bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetId", None, None, 0, -1, None)
        os.close(1)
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


def set_connected(value):
    global connected, resolved
    connected = value
    unresolved = scenario.get("link", {}).get("never_resolves")
    changed("org.bluez.Bearer.LE1" if scenario.get("bearer") and not scenario.get("bearer_empty") else "org.bluez.Device1", "Connected", value)
    if value:
        changed("org.bluez.Device1", "Connected", True)
        resolved = False
        if not unresolved:
            GLib.timeout_add(50, resolve)
    return False


def on_link(sender, interface, method, call):
    """Connects or disconnects the scripted device. `link` says how BlueZ behaves."""
    global connected
    how = scenario.get("link", {})
    log.write(f"via={interface}\n")
    if scenario.get("bearer_silent") and interface != "org.bluez.Device1":
        return  # BlueZ 5.85 has these methods if experimental features are on, but never answers.
    if method == "Connect":
        if how.get("service_stops"):
            os._exit(0)
        elif how.get("error"):
            call.return_dbus_error(how["error"], "scripted failure")
        elif how.get("already"):
            # Another program connects first.
            how.pop("already")
            set_connected(True)
            call.return_dbus_error("org.bluez.Error.AlreadyConnected", "already connected")
        elif connected and interface == "org.bluez.Device1":
            call.return_value(None)
        elif connected:
            call.return_dbus_error("org.bluez.Error.AlreadyConnected", "already connected")
        elif connecting:
            call.return_dbus_error("org.bluez.Error.InProgress", "connecting")
        else:
            connecting.append(call)
            if how.get("classic_drops_ms"):
                GLib.timeout_add(how.pop("classic_drops_ms"), classic_drops)
            if how.get("others_cancel_ms"):
                GLib.timeout_add(how.pop("others_cancel_ms"), cancelled_by_others)
            elif how.get("hang_once"):
                how.pop("hang_once")
            elif not how.get("hang"):
                GLib.timeout_add(how.get("after_ms", 100), finish_connecting)
        return
    log.write(f"dropped_via={interface}\n")
    if connected and interface != "org.bluez.Device1" and not scenario.get("classic"):
        return  # BlueZ 5.88 neither disconnects nor answers here if the address is random.
    if how.get("disconnect_error"):
        call.return_dbus_error(how["disconnect_error"], "scripted failure")
    elif connecting and how.get("survives_cancel"):
        # BlueZ 5.88 does this to an attempt that began beside a Classic connection which has dropped since.
        call.return_value(None)
    elif connecting and interface == "org.bluez.Device1":
        attempt = connecting.pop()
        if attempt == "foreign":
            log.write("foreign=cancelled\n")
        elif attempt.get_interface_name() == "org.bluez.Device1":
            # BlueZ never answers a cancelled attempt that came through the bearer interface.
            attempt.return_dbus_error("org.bluez.Error.Failed", "br-connection-canceled")
        call.return_value(None)
    elif not connected:
        # BlueZ does not cancel an attempt through the bearer interface.
        call.return_dbus_error("org.bluez.Error.NotConnected", "not connected")
    else:
        def down():
            global connected
            connected = False
            call.return_value(None)
            # The announcement may follow the reply.
            GLib.timeout_add(20, set_connected, False)
            return False
        GLib.timeout_add(how.get("down_ms", 0), down)


connecting = []


def finish_connecting():
    if connecting:
        call = connecting.pop()
        how = scenario["link"]
        if how.get("never_resolves"):
            global connected, resolved
            connected, resolved = True, False
            changed("org.bluez.Device1", "Connected", True)
        else:
            set_connected(True)
        if how.get("classic_joins"):
            scenario["classic"] = True
            changed("org.bluez.Bearer.BREDR1", "Connected", True)
        if how.pop("reply_lost_once", False):
            pass  # The link comes up, but its caller never hears of it.
        elif how.get("late_reply"):
            held.append(call)
        else:
            call.return_value(None)
        if how.get("drops_after_ms"):
            GLib.timeout_add(how["drops_after_ms"], foreign_reconnect)
    return False


def classic_drops():
    scenario["classic"] = False
    changed("org.bluez.Device1", "Connected", False)
    return False


def cancelled_by_others():
    """Another program disconnects the device on every link. The attempt gets no reply."""
    connecting.clear()
    scenario["classic"] = False
    changed("org.bluez.Device1", "Connected", False)
    return False


def foreign_reconnect():
    """The link drops, and another program starts to connect again at once."""
    set_connected(False)
    connecting.append("foreign")
    return False


def scan_event(event, name=None, details=None):
    path = f"{ADAPTER}/dev_C0_00_00_00_00_{name}"
    if event == "add":
        nearby[name] = details
        emit("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "(oa{sa{sv}})", path, nearby_object(name))
    elif event == "change":
        nearby[name].update(details)
        device = nearby_object(name)["org.bluez.Device1"]
        emit(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "(sa{sv}as)", "org.bluez.Device1",
             {name: device[name] for name in ("RSSI" if key == "Broken" else key for key in details)}, [])
    elif event == "silence":
        emit(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "(sa{sv}as)", "org.bluez.Device1",
             {"Connected": GLib.Variant("b", False)}, ["RSSI"])
        nearby[name].pop("RSSI")
    elif event == "remove":
        del nearby[name]
        removed(path, "org.bluez.Device1")
    elif event == "power_off":
        scanners.clear()
        changed("org.bluez.Adapter1", "Powered", False, path=ADAPTER)
    elif event == "adapter_removed":
        scanners.clear()
        removed(ADAPTER, "org.bluez.Adapter1")
    elif event == "restart":
        scanners.clear()
        act("restart")
    return False


def on_adapter(sender, method, args, call):
    how = scenario.get("scan", {})
    Gio.bus_watch_name_on_connection(bus, sender, Gio.BusNameWatcherFlags.NONE, None, forget_client)
    if method == "SetDiscoveryFilter":
        options = args.unpack()[0]
        log.write("filter=" + json.dumps(options, sort_keys=True).replace(" ", "") + "\n")
        call.return_value(None)
    elif method == "StartDiscovery":
        if how.get("error"):
            call.return_dbus_error(how["error"], "scripted failure")
        elif sender in scanners:
            call.return_dbus_error("org.bluez.Error.InProgress", "already scanning")
        elif how.get("slow_start_ms"):
            starting.add(sender)
            GLib.timeout_add(how.pop("slow_start_ms"), started_scan, sender, call, True)
        else:
            started_scan(sender, call)
    elif sender in starting:
        # BlueZ 5.88 does this, and then goes on to scan.
        call.return_dbus_error("org.bluez.Error.InProgress", "Operation already in progress")
    elif sender not in scanners:
        call.return_dbus_error("org.bluez.Error.Failed", "No discovery started")
    else:
        scanners.discard(sender)
        call.return_value(None)


def started_scan(sender, call, slow=False):
    if slow and sender not in starting:
        return False  # It left while the scan was starting.
    starting.discard(sender)
    scanners.add(sender)
    call.return_value(None)
    for after_ms, *event in scenario.get("scan", {}).get("events", []):
        GLib.timeout_add(after_ms, scan_event, *event)
    return False


def on_descriptor(path, method, args, call):
    index = int(path[-4:], 16) - 0x10
    if scenario.get("descriptor_loss"):
        held.append(call)
        act("link_loss")
    elif scenario.get("error"):
        call.return_dbus_error(scenario["error"], "scripted failure")
    elif method == "ReadValue":
        call.return_value(GLib.Variant("(ay)", (scenario["descriptors"][index],)))
    else:
        value, options = args.unpack()
        log.write(f"write={path[-4:]}:{len(options)}:{bytes(value).hex()}\n")
        scenario["descriptors"][index] = value
        call.return_value(None)


def on_call(_bus, sender, path, interface, method, args, call):
    global reads, client
    client = sender
    if path == ADAPTER or interface.endswith(("Device1", "LE1", "Descriptor1")):
        log.write(method + "\n")
        if path == ADAPTER:
            on_adapter(sender, method, args, call)
        elif interface.endswith("Descriptor1"):
            on_descriptor(path, method, args, call)
        else:
            on_link(sender, interface, method, call)
        return
    reads += method == "ReadValue"
    log.write(method + "\n")
    if method == "GetManagedObjects":
        log.write(f"rules={count_rules(sender)}\nnotifiers={len(notifiers)}\nscanners={len(scanners)}\nlinked={int(connected or bool(connecting))}\n")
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
        call.return_dbus_error(scenario["error"], scenario.get("message", "scripted failure"))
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
manager, characteristic, descriptor, device, bearer, adapter = Gio.DBusNodeInfo.new_for_xml(XML).interfaces
bus.register_object("/", manager, on_call, None, None)
bus.register_object(ADAPTER, adapter, on_call, None, None)
bus.register_object(DEVICE, device, on_call, None, None)
if scenario.get("bearer"):
    bus.register_object(DEVICE, bearer, on_call, None, None)
if scenario.get("other"):
    bus.register_object(OTHER + "/service0001/char0002", characteristic, on_call, None, None)
for path in objects():
    if "/desc" in path:
        bus.register_object(path, descriptor, on_call, None, None)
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
