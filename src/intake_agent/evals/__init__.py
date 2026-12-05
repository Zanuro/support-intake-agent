"""Eval harness (TASK-010): measures each part of the system against labelled data.

`metrics` and `checks` are pure, `datasets` loads and validates the labelled data, one module per
suite runs it through the real ports (built by the factory), `report` renders the results.
"""
