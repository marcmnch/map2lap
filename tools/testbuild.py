"""The build switches measure.py gives the test tracks (an explicit environment choice still wins): the generator page's
2 m initial tree spacing. The engine's code key (revisit.code_key) holds every BNE_* switch, so measure.py --kn5 and
compare_parts.py set them too, or a track built by measure.py looks built with other code."""
import os

SWITCHES = {"BNE_TREE_SPACING_M": "2"}


def use():
    """Set the switches this process does not set already."""
    for name, value in SWITCHES.items():
        os.environ.setdefault(name, value)
