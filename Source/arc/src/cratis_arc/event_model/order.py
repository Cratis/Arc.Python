# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Puts the slices of an event model in the order they are read: a fact is drawn before whatever uses it.

A view or an automation depends on the slices that own the events it consumes, so it comes after them. Features and
modules follow the same order (a feature is as late as its latest slice), and a feature's own slices come before its
sub-features. Where nothing decides, state changes come before views and automations, then names. A cycle is broken
where it is found, so the order is always total and stable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .builder import Key, Slice

__all__ = ["dependencies", "sort"]


def sort(slices: list[Slice]) -> list[Slice]:
    """The slices in reading order, depth first: a feature's slices, then its sub-features."""
    ranks = _ranks(slices)
    by_module: dict[str, list[Slice]] = {}
    for item in slices:
        by_module.setdefault(item.module, []).append(item)
    ordered: list[Slice] = []
    for _, group in _arrange(by_module, ranks):
        ordered.extend(_node(group, 0, ranks))
    return ordered


def dependencies(item: Slice) -> list[Key]:
    """The slices whose events a view or an automation consumes."""
    if item.type not in (1, 2):
        return []
    owners = [e.owner for e in item.external if e.owner is not None and e.owner != item.key]
    return list(dict.fromkeys(owners))


def _node(slices: list[Slice], depth: int, ranks: dict[Key, int]) -> list[Slice]:
    own = [s for s in slices if len(s.path) == depth]
    deeper: dict[str, list[Slice]] = {}
    for item in slices:
        if len(item.path) > depth:
            deeper.setdefault(item.path[depth], []).append(item)
    children: list[Slice] = []
    for _, group in _arrange(deeper, ranks):
        children.extend(_node(group, depth + 1, ranks))
    return sorted(own, key=lambda s: (ranks[s.key], s.type, s.name)) + children


def _arrange(groups: dict[str, list[Slice]], ranks: dict[Key, int]) -> list[tuple[str, list[Slice]]]:
    """Siblings in dependency order; among those ready, the one whose latest slice is earliest, then by name."""
    remaining = [(name, slices, {s.key for s in slices}) for name, slices in groups.items()]
    everything = list(remaining)
    placed: list[tuple[str, list[Slice]]] = []
    while remaining:
        placed_names = {name for name, _ in placed}
        ready = [g for g in remaining if all(n in placed_names for n in _needs(g[1], g[2], everything))]
        pool = ready or remaining
        chosen = min(pool, key=lambda g: (max(ranks[s.key] for s in g[1]), g[0]))
        remaining.remove(chosen)
        placed.append((chosen[0], chosen[1]))
    return placed


def _needs(slices: list[Slice], own: set[Key], everything: list[tuple[str, list[Slice], set[Key]]]) -> list[str]:
    owners = {d for s in slices for d in dependencies(s) if d not in own}
    return [name for name, _, keys in everything if owners & keys]


def _ranks(slices: list[Slice]) -> dict[Key, int]:
    """The longest chain of slices each slice depends on."""
    by_key = {s.key: s for s in slices}
    ranks: dict[Key, int] = {}

    def rank(key: Key, visiting: frozenset[Key]) -> int:
        if key in ranks:
            return ranks[key]
        deps = [d for d in dependencies(by_key[key]) if d in by_key and d not in visiting]
        value = max((rank(d, visiting | {key}) for d in deps), default=-1) + 1
        ranks[key] = value
        return value

    for item in slices:
        rank(item.key, frozenset())
    return ranks
