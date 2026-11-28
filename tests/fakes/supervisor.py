"""A stand-in for CircuitPython's supervisor module."""


class _Runtime:
    usb_connected = True


runtime = _Runtime()
