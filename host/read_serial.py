"""Print whatever the Feather writes to its USB serial port for a few seconds."""
import glob, os, select, sys, termios, time

secs = float(sys.argv[1]) if len(sys.argv) > 1 else 6
port = sorted(glob.glob("/dev/cu.usbmodem*"))[0]
fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
attrs = termios.tcgetattr(fd)
attrs[0] = attrs[1] = attrs[3] = 0
attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
termios.tcsetattr(fd, termios.TCSANOW, attrs)
end = time.time() + secs
while time.time() < end:
    if select.select([fd], [], [], 0.2)[0]:
        sys.stdout.write(os.read(fd, 4096).decode("utf-8", "replace"))
        sys.stdout.flush()
os.close(fd)
