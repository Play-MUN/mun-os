"""The behaviour cases of scripts/equivalence.py, one module a case.

Each holds the stand-ins and the script of its case and one function,
`observe_<case>(service)`, which is given the service module of a tree
and returns what that code did, as plain data the comparison can read.
`BEHAVIOUR` names them for the script: the service each one observes and
its function. A new case is a module here and a line there."""
from typing import Callable, Dict

from .card_link import observe_card_link
from .card_saves import observe_card_saves
from .card_wire import observe_card_wire
from .directory_saves import observe_directory_saves
from .display_hold import observe_display_hold
from .save_units import observe_save_units

BEHAVIOUR: Dict[str, "tuple[str, Callable]"] = {"display_hold": ("mun-launchd", observe_display_hold),
                                                "card_wire": ("mun-cardd", observe_card_wire),
                                                "card_link": ("mun-launchd", observe_card_link),
                                                "card_saves": ("mun-cardd", observe_card_saves),
                                                "save_units": ("mun-launchd", observe_save_units),
                                                "directory_saves": ("mun-launchd", observe_directory_saves)}
