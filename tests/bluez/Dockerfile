# The Bluetooth service of one distribution, on the private bus that run.sh starts.
ARG BASE
FROM ${BASE}
RUN if command -v dnf >/dev/null; then dnf -q -y install bluez; \
    else apt-get update -qq && apt-get install -y -qq --no-install-recommends bluez; fi
CMD ["sh", "-c", "for d in /usr/libexec/bluetooth/bluetoothd /usr/lib/bluetooth/bluetoothd; do [ -x $d ] && exec $d -n $BLUEZ_ARGS; done; exit 1"]
