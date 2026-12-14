"""Module entrypoint for `python -m oci_a1_provisioner`."""

import sys

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
