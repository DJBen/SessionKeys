"""A stand-in for CircuitPython's usb_cdc, for running padlink.py on a Mac."""


class Serial:
    def __init__(self):
        self.timeout = None
        self.incoming = b""
        self.written = b""

    @property
    def in_waiting(self):
        return len(self.incoming)

    def read(self, count):
        out, self.incoming = self.incoming[:count], self.incoming[count:]
        return out

    def write(self, data):
        self.written += bytes(data)

    def reset_input_buffer(self):
        self.incoming = b""


data = Serial()
