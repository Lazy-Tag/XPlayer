#!/usr/bin/env python3
"""Compatible command and import entry point for the overall experiment suite."""

import sys

from experiments import overall


if __name__ == "__main__":
    overall.main()
else:
    sys.modules[__name__] = overall
