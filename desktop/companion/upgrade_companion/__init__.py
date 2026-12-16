"""Upgrade companion: lets Upgrade's Live agent see and control this Windows computer.

It connects to the Live brain in the Upgrade backend as the "computer" client
(see src/services/live/protocol.py): it reads the active window's controls
through UI Automation, clicks, types, presses keys and opens apps, records the
microphone while the talk keys are held, and plays the brain's speech.
"""

__version__ = "0.1.0"

# Mirrors src/services/live/protocol.py (the companion ships without the backend code).
PROTOCOL_VERSION = 1
SAMPLE_RATE = 16000
CONFIRM_TIMEOUT = 60.0
