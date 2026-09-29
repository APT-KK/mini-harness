"""Backoff schedules. (Not used by the client's retry decorator.)"""


def exponential(base=0.5, factor=2, attempts=3):
    return [base * factor ** i for i in range(attempts)]


def linear(step=1.0, attempts=3):
    return [step * (i + 1) for i in range(attempts)]
