"""A stand-in for a Minecraft server for the tests: it prints a line, then reads its console.

`obey` (default) exits when it gets `stop`. `ignore` never does, so the helper has to end it.
"""
import sys

print('Done (0.1s)! For help, type "help"', flush=True)
mode = sys.argv[1] if len(sys.argv) > 1 else "obey"
for line in sys.stdin:
    if line.strip() == "stop" and mode != "ignore":
        print("Stopping the server", flush=True)
        break
    print("got: " + line.strip(), flush=True)
