#!/usr/bin/env python3
"""Compatible command and import entry point for the QoE experiment runner."""

import sys

from experiments import qoe


if __name__ == "__main__":
    qoe.cli()
else:
    sys.modules[__name__] = qoe
