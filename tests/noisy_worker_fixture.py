import sys


print("worker stdout diagnostic")
print("worker stderr diagnostic", file=sys.stderr)
raise RuntimeError("worker traceback diagnostic")
