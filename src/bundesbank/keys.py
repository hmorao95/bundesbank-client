"""
This module handles dataflow references, series ids and series keys.

The Bundesbank quotes a series by its full id, the dataflow and the key
(``BBEX3.D.USD.EUR.BB.AC.000``); a key has one code per dimension of the
dataflow's data structure. Key building and parsing come from
:mod:`wrapkit.sdmx`; the Bundesbank's agency, series ids and the code checks
against a parsed structure stay here.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import re  # For validating series ids
from collections.abc import Mapping, Sequence  # For the key argument type

from wrapkit import sdmx  # For parsing dataflows and checking codes

__all__ = ["AGENCY", "KeySpec", "split_series_id"]

#: The only maintenance agency of the service's dataflows.
AGENCY = "BBK"

#: What a series key argument accepts: a key string (``D.USD+JPY.EUR.BB.AC.000``;
#: empty parts are wildcards, ``+`` joins alternatives), a mapping of
#: dimension ids to a code, a list of codes or ``None`` (wildcard), or
#: ``None`` for every series of the dataflow.
KeySpec = str | Mapping[str, str | Sequence[str] | None] | None

# A full series id: the dataflow, a dot, then the key.
_SERIES_ID = re.compile(r"^([A-Za-z0-9_@$\-]+)\.([A-Za-z0-9_@$\-+.]+)$")


def split_series_id(series_id: str) -> tuple[str, str]:
    """
    This function splits a Bundesbank series id into its dataflow and key.

    Args:
        series_id (str): Such as ``BBEX3.D.USD.EUR.BB.AC.000``, as quoted on
            the Bundesbank's website. Blanks are ignored.

    Returns:
        tuple[str, str]: The dataflow (``BBEX3``) and the key
        (``D.USD.EUR.BB.AC.000``).

    Raises:
        ValueError: If it is not a dataflow followed by a key.
    """
    text = re.sub(r"\s+", "", str(series_id))
    m = _SERIES_ID.match(text)
    if not m:
        msg = (
            f"{series_id!r} is not a Bundesbank series id (the dataflow, a dot, "
            "then the key, such as BBEX3.D.USD.EUR.BB.AC.000)."
        )
        raise ValueError(msg)
    return m[1], m[2]


def _flow_id(flow: str) -> str:
    """
    This function checks a dataflow reference and returns its id.

    Args:
        flow (str): ``BBEX3``, ``BBK,BBEX3`` or ``BBK,BBEX3,1.0``.

    Returns:
        str: The dataflow id (``BBEX3``), as given (the service ignores
        case).

    Raises:
        ValueError: If it is not a dataflow reference, or names another
            agency.
    """
    ref = sdmx.parse_flow(flow, default_agency=AGENCY, example="BBEX3")
    if ref.agency != AGENCY:
        msg = f"The Bundesbank's dataflows belong to the agency {AGENCY}, not {ref.agency}."
        raise ValueError(msg)
    return ref.id


def _find_component(spec: sdmx.Structure, name: str) -> sdmx.Component:
    """
    This function finds a dimension or attribute by id, ignoring case.

    Args:
        spec (sdmx.Structure): The structure.
        name (str): The id.

    Returns:
        sdmx.Component: The component.

    Raises:
        ValueError: If there is none.
    """
    wanted = name.strip().upper()
    found = {c.id.upper(): c for c in (*spec.attributes, *spec.dimensions)}.get(wanted)
    if found is None:
        dims = ", ".join(d.id for d in spec.dimensions)
        msg = f"{spec.flow.id} has no dimension {name!r}; its dimensions are {dims}."
        raise ValueError(msg)
    return found


def _check_codes(spec: sdmx.Structure, key: str) -> None:
    """
    This function checks every code of a key against its dimension's code list.

    Args:
        spec (sdmx.Structure): The structure.
        key (str): The key, one part per dimension.

    Raises:
        ValueError: If a code is not in its dimension's code list (with a
            hint when only its case differs).
    """
    for dim, part in zip(spec.dimensions, key.split("."), strict=True):
        listing = spec.codelists.get(dim.codelist) if dim.codelist else None
        if not listing:
            continue
        for code in filter(None, part.split("+")):
            if code in listing:
                continue
            close = [c for c in listing if c.lower() == code.lower()]
            hint = f" Did you mean {close[0]!r}?" if close else ""
            msg = (
                f"{code!r} is not a code of {spec.flow.id}'s {dim.id}.{hint} "
                f"See codes({spec.flow.id!r}, {dim.id!r})."
            )
            raise ValueError(msg)
