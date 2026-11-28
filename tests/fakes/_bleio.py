"""A stand-in for CircuitPython's _bleio, for running firmware/padlink.py on a Mac.

It copies the behaviours padlink depends on, as read from the CircuitPython
10.3.2 source (ports/nordic/common-hal/_bleio): start_advertising refuses to
run twice without stop_advertising in between, notifications are cut to the
packet size, a write longer than the characteristic is refused, and a full
receive buffer drops the newest bytes. It is NOT the real radio.

The sim_* methods on `adapter` play the part of the Mac.
"""


class BluetoothError(Exception):
    pass


class UUID:
    def __init__(self, value):
        self.value = value.lower()


class Attribute:
    NO_ACCESS, OPEN = 0, 1


class Service:
    def __init__(self, uuid):
        self.uuid = uuid
        adapter.services.append(self)


class Characteristic:
    BROADCAST, INDICATE, NOTIFY, READ, WRITE, WRITE_NO_RESPONSE = 1, 2, 4, 8, 16, 32

    @classmethod
    def add_to_service(cls, service, uuid, *, properties=0, read_perm=Attribute.OPEN,
                       write_perm=Attribute.OPEN, max_length=20):
        self = cls()
        self.uuid, self.properties, self.max_length = uuid, properties, max_length
        self.read_perm, self.write_perm = read_perm, write_perm
        self.buffer = None
        adapter.characteristics[uuid.value] = self
        return self

    @property
    def value(self):
        return b""

    @value.setter
    def value(self, data):
        if len(data) > self.max_length:
            raise ValueError("Value length > max_length")
        central = adapter.central
        if central and central["subscribed"] and self.properties & self.NOTIFY:
            if not adapter.connected:
                raise BluetoothError("not connected")
            central["notify"](bytes(data[:central["packet"]]))


class CharacteristicBuffer:
    def __init__(self, characteristic, *, timeout=1.0, buffer_size=64):
        self.size = buffer_size
        self.data = b""
        characteristic.buffer = self

    @property
    def in_waiting(self):
        return len(self.data)

    def read(self, count=None):
        count = len(self.data) if count is None else count
        out, self.data = self.data[:count], self.data[count:]
        return out

    def reset_input_buffer(self):
        self.data = b""


class Connection:
    def __init__(self, packet):
        self.max_packet_length = packet
        self.connection_interval = 15.0
        self.connected = True

    def disconnect(self):
        adapter.sim_disconnect()


class Adapter:
    def __init__(self):
        self.reset()

    def reset(self):
        self.enabled = False
        self.name = "CIRCUITPY"
        self.services = []
        self.characteristics = {}
        self.central = None
        self.connections = ()
        self.advertising = False
        self.advert = None
        self._user_advertising = False
        self.advert_starts = 0

    @property
    def connected(self):
        return bool(self.connections)

    def start_advertising(self, data, *, scan_response=None, connectable=True, interval=0.1):
        if self._user_advertising:
            raise BluetoothError("Already advertising.")
        if len(data) > 31:
            raise BluetoothError("Data too large for advertisement packet")
        self.advert = bytes(data)
        self.advertising = self._user_advertising = True
        self.advert_starts += 1

    def stop_advertising(self):
        self.advertising = self._user_advertising = False

    # ---- the Mac's side -----------------------------------------------------
    def sim_connect(self, notify, packet=20):
        assert self.advertising, "the pad is not advertising"
        self.advertising = False            # but _user_advertising stays set
        self.central = {"notify": notify, "packet": packet, "subscribed": False}
        self.connections = (Connection(packet),)

    def sim_subscribe(self):
        self.central["subscribed"] = True

    def sim_write(self, uuid, data):
        target = self.characteristics[uuid.lower()]
        if not self.connected:
            raise BluetoothError("not connected")
        if target.write_perm != Attribute.OPEN or len(data) > target.max_length:
            raise BluetoothError("write refused")
        room = target.buffer.size - len(target.buffer.data)
        target.buffer.data += bytes(data)[:room]

    def sim_disconnect(self):
        self.connections = ()
        self.central = None


adapter = Adapter()
