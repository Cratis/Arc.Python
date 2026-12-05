# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""Renders the TypeScript of commands, queries, models and enums.

The output follows the templates of the Arc on .NET proxy generator, in the form Arc for Elixir emits them (type-only
imports, so it compiles with ``verbatimModuleSyntax``), so ``@cratis/arc`` and ``@cratis/arc.react`` consume it
unchanged.
"""

from __future__ import annotations

import enum
import typing
from dataclasses import dataclass
from typing import Any

from ..descriptors import CommandDescriptor, QueryDescriptor
from ..naming import camel
from ..types import FieldInfo, _constraints_from_metadata, fields_of
from .rules import Rule, rules_for
from .typescript import Layout, TsType, enum_is_numeric, import_lines, map_shape, type_name

__all__ = ["render_command", "render_enum", "render_model", "render_query"]

NOTICE = "// **DO NOT EDIT** - This file is an automatically generated file."


@dataclass(frozen=True)
class _Property:
    field: FieldInfo
    camel: str
    mapping: TsType

    @property
    def ts(self) -> str:
        return self.mapping.ts

    @property
    def doc(self) -> str | None:
        return self.field.description


def _property(f: FieldInfo) -> _Property:
    return _Property(f, camel(f.name), map_shape(f.shape))


def _join(lines: list[str]) -> str:
    return "\n".join(lines) + "\n"


def _doc_block(doc: str | None) -> list[str]:
    return ["/**", f" * {doc}", " */"] if doc else []


def _doc_member(doc: str | None) -> list[str]:
    return ["", "    /**", f"     * {doc}", "     */"] if doc else []


def _roles(roles: tuple[str, ...]) -> str:
    return ", ".join(f"'{r}'" for r in roles)


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _validator(name: str, rules: list[Rule], generic: str) -> list[str]:
    if not rules:
        return []
    return [
        f"export class {name}Validator extends {generic} {{",
        "    constructor() {",
        "        super();",
        *(r.line() for r in rules),
        "    }",
        "}",
        "",
    ]


# -- commands ---------------------------------------------------------------------------------------------------


def render_command(descriptor: CommandDescriptor, layout: Layout, folder: str, segments_to_skip: int) -> str:
    """The TypeScript of a command: interface, validator, ``Command`` class and ``use`` hook."""
    name = descriptor.name
    props = [_property(f) for f in descriptor.fields]
    response = map_shape(descriptor.response) if descriptor.response is not None else None
    generic = f", {response.ts}" if response is not None else ""
    rules = rules_for(descriptor.fields)
    location = descriptor.location(segments_to_skip)
    mappings = [p.mapping for p in props] + ([response] if response is not None else [])

    lines = [
        NOTICE,
        f"import {{ Command{', CommandValidator' if rules else ''} }} from '@cratis/arc/commands';",
        "import { type ClearCommandValues, type SetCommandValues, useCommand } from '@cratis/arc.react/commands';",
        "import { SliceLocation as ArcSliceLocation, PartIdentity, PropertyDescriptor } from '@cratis/arc/reflection';",
        *import_lines(mappings, folder, layout),
        "",
        *_doc_block(descriptor.doc),
        f"export interface I{name} {{",
    ]
    for p in props:
        lines += [*_doc_member(p.doc), f"    {p.camel}?: {p.ts};"]
    lines += ["}", ""]
    lines += _validator(name, rules, f"CommandValidator<I{name}>")
    lines += [
        *_doc_block(descriptor.doc),
        f"export class {name} extends Command<I{name}{generic}> implements I{name} {{",
        "    static readonly sliceLocation: ArcSliceLocation = "
        f"new ArcSliceLocation('{location.module}', '{location.feature}', '{location.slice}');",
        "    static readonly part: PartIdentity = new PartIdentity("
        f"'{descriptor.full_name}', '{location.module}', '{location.feature}', '{location.slice}');",
        f"    readonly route: string = '{descriptor.route}';",
    ]
    if rules:
        lines.append(f"    readonly validation: CommandValidator = new {name}Validator();")
    lines += [
        f"    readonly treatWarningsAsErrors: boolean = {_bool(descriptor.options.treat_warnings_as_errors)};",
        f"    readonly roles: string[] = [{_roles(descriptor.authorization.roles)}];",
        "    readonly propertyDescriptors: PropertyDescriptor[] = [",
        *(
            f"        new PropertyDescriptor('{p.camel}', {p.mapping.ctor}, {_bool(not p.field.required)}),"
            for p in props
        ),
        "    ];",
        "",
        *(f"    #{p.camel}{'!' if p.field.required else '?'}: {p.ts};" for p in props),
        "",
        "    constructor() {",
        f"        super({response.ctor}, {_bool(response.enumerable)});"
        if response is not None
        else "        super(Object, false);",
        "    }",
        "",
        "    get requestParameters(): string[] {",
        "        return [",
        "        ];",
        "    }",
        "",
    ]
    for p in props:
        undefined = "" if p.field.required else " | undefined"
        lines += [
            *_doc_member(p.doc),
            f"    get {p.camel}(): {p.ts}{undefined} {{",
            f"        return this.#{p.camel};",
            "    }",
            "",
            f"    set {p.camel}(value: {p.ts}{undefined}) {{",
            f"        this.#{p.camel} = value;",
            f"        this.propertyChanged('{p.camel}');",
            "    }",
        ]
    lines += [
        "",
        f"    static use(initialValues?: I{name}): [{name}, SetCommandValues<I{name}>, ClearCommandValues] {{",
        f"        return useCommand<{name}, I{name}{generic}>({name}, initialValues);",
        "    }",
        "}",
    ]
    return _join(lines)


# -- queries ----------------------------------------------------------------------------------------------------


def query_parameters(descriptor: QueryDescriptor) -> list[FieldInfo]:
    """The query's arguments as fields, with the constraints of ``Annotated[..., Field(...)]`` annotations."""
    result = []
    for p in descriptor.parameters:
        metadata: tuple[Any, ...] = ()
        if typing.get_origin(p.annotation) is typing.Annotated:
            # Field(...) carries its constraints as metadata of its own.
            metadata = tuple(
                inner for item in typing.get_args(p.annotation)[1:] for inner in (item, *getattr(item, "metadata", ()))
            )
        result.append(
            FieldInfo(
                name=p.name,
                shape=p.shape,
                required=p.required,
                annotation=p.annotation,
                constraints=_constraints_from_metadata(metadata),
            )
        )
    return result


_HTTP_METHODS = {"GET": "Get", "QUERY": "Query"}
_REFLECTION_IMPORTS = (
    "import { SliceLocation as ArcSliceLocation, ParameterDescriptor, PartIdentity } from '@cratis/arc/reflection';"
)


def _query_imports(many: bool, observable: bool, has_sort: bool, has_rules: bool, http: str | None) -> list[str]:
    method = ", QueryHttpMethod" if http else ""
    validator = ", QueryValidator" if has_rules else ""
    base = "ObservableQueryFor" if observable else "QueryFor"
    if many and observable:
        sorting = ", SortingActions, SortingActionsForObservableQuery" if has_sort else ""
        first = (
            f"import {{ type ChangeSet, {base}, Paging{method}, QueryResultWithState{validator}, Sorting{sorting} }} "
            "from '@cratis/arc/queries';"
        )
        second = (
            "import { ObservableQueryWhen, type SetPage, type SetPageSize, type SetSorting, useChangeStream, "
            "useObservableQuery, useObservableQueryWithPaging, useSuspenseObservableQuery, "
            "useSuspenseObservableQueryWithPaging } from '@cratis/arc.react/queries';"
        )
    elif many:
        sorting = ", SortingActions, SortingActionsForQuery" if has_sort else ""
        first = (
            f"import {{ Paging, {base}{method}, QueryResultWithState{validator}, Sorting{sorting} }} "
            "from '@cratis/arc/queries';"
        )
        second = (
            "import { type PerformQuery, QueryWhen, type SetPage, type SetPageSize, type SetSorting, useQuery, "
            "useQueryWithPaging, useSuspenseQuery, useSuspenseQueryWithPaging } from '@cratis/arc.react/queries';"
        )
    elif observable:
        first = f"import {{ {base}{method}, QueryResultWithState{validator} }} from '@cratis/arc/queries';"
        second = (
            "import { ObservableQueryWhen, useObservableQuery, useSuspenseObservableQuery } "
            "from '@cratis/arc.react/queries';"
        )
    else:
        first = f"import {{ {base}{method}, QueryResultWithState{validator} }} from '@cratis/arc/queries';"
        second = (
            "import { type PerformQuery, QueryWhen, type SetSorting, useQuery, useSuspenseQuery } "
            "from '@cratis/arc.react/queries';"
        )
    return [
        NOTICE,
        first,
        second,
        _REFLECTION_IMPORTS,
    ]


def _sort_classes(name: str, model_type: str, fields: list[str], sorting: str) -> list[str]:
    lines = [f"class {name}SortBy {{"]
    lines += [f"    private _{f}: {sorting}<{model_type}>;" for f in fields]
    lines += ["", f"    constructor(readonly query: {name}) {{"]
    lines += [f"        this._{f} = new {sorting}<{model_type}>('{f}', query);" for f in fields]
    lines += ["    }", ""]
    for f in fields:
        lines += [f"    get {f}(): {sorting}<{model_type}> {{", f"        return this._{f};", "    }", ""]
    lines += ["}", "", f"class {name}SortByWithoutQuery {{"]
    lines += [f"    private _{f}: SortingActions  = new SortingActions('{f}');" for f in fields]
    lines += [""]
    for f in fields:
        lines += [f"    get {f}(): SortingActions {{", f"        return this._{f};", "    }", ""]
    lines += ["}", ""]
    return lines


def _args(*items: str | None) -> str:
    return ", ".join(i for i in items if i)


def _use_methods(name: str, model: str, many: bool, observable: bool, has_params: bool) -> list[str]:
    decl = f"args?: {name}Parameters" if has_params else None
    passed = "args" if has_params else "undefined"
    generic = f", {name}Parameters" if has_params else ""
    perform = f"PerformQuery<{name}Parameters>" if has_params else "PerformQuery"
    paging_decl = _args("pageSize: number", decl, "sorting?: Sorting")
    if many and observable:
        result = f"[QueryResultWithState<{model}[]>, SetSorting]"
        paged = f"[QueryResultWithState<{model}[]>, SetSorting, SetPage, SetPageSize]"
        return [
            f"    static use({_args(decl, 'sorting?: Sorting')}): {result} {{",
            f"        return useObservableQuery<{model}[], {name}{generic}>({name}, {passed}, sorting);",
            "    }",
            "",
            f"    static useWithPaging({paging_decl}): {paged} {{",
            f"        return useObservableQueryWithPaging<{model}[], {name}>"
            f"({name}, new Paging(0, pageSize), {passed}, sorting);",
            "    }",
            "",
            f"    static useSuspense({_args(decl, 'sorting?: Sorting')}): {result} {{",
            f"        return useSuspenseObservableQuery<{model}[], {name}{generic}>({name}, {passed}, sorting);",
            "    }",
            "",
            f"    static useSuspenseWithPaging({paging_decl}): {paged} {{",
            f"        return useSuspenseObservableQueryWithPaging<{model}[], {name}>"
            f"({name}, new Paging(0, pageSize), {passed}, sorting);",
            "    }",
            "",
            f"    static useChangeStream({_args(decl, f'getKey?: (item: {model}) => unknown', 'sorting?: Sorting')}): "
            f"ChangeSet<{model}> {{",
            f"        return useChangeStream<{model}, {name}{generic}>({name}, {passed}, getKey, sorting);",
            "    }",
            "",
            f"    static when(condition: boolean): ObservableQueryWhen<{name}, {model}[]{generic}> {{",
            f"        return new ObservableQueryWhen<{name}, {model}[]{generic}>({name}, condition);",
            "    }",
        ]
    if many:
        result = f"[QueryResultWithState<{model}[]>, {perform}, SetSorting]"
        paged = f"[QueryResultWithState<{model}[]>, PerformQuery, SetSorting, SetPage, SetPageSize]"
        return [
            f"    static use({_args(decl, 'sorting?: Sorting')}): {result} {{",
            f"        return useQuery<{model}[], {name}{generic}>({name}, {passed}, sorting);",
            "    }",
            "",
            f"    static useWithPaging({paging_decl}): {paged} {{",
            f"        return useQueryWithPaging<{model}[], {name}>"
            f"({name}, new Paging(0, pageSize), {passed}, sorting);",
            "    }",
            "",
            f"    static useSuspense({_args(decl, 'sorting?: Sorting')}): {result} {{",
            f"        return useSuspenseQuery<{model}[], {name}{generic}>({name}, {passed}, sorting);",
            "    }",
            "",
            f"    static useSuspenseWithPaging({paging_decl}): {paged} {{",
            f"        return useSuspenseQueryWithPaging<{model}[], {name}>"
            f"({name}, new Paging(0, pageSize), {passed}, sorting);",
            "    }",
            "",
            f"    static when(condition: boolean): QueryWhen<{name}, {model}[]{generic}> {{",
            f"        return new QueryWhen<{name}, {model}[]{generic}>({name}, condition);",
            "    }",
        ]
    pass_args = ", args" if has_params else ""
    if observable:
        return [
            f"    static use({decl or ''}): [QueryResultWithState<{model}>] {{",
            f"        const [result] = useObservableQuery<{model}, {name}{generic}>({name}{pass_args});",
            "        return [result];",
            "    }",
            "",
            f"    static useSuspense({decl or ''}): [QueryResultWithState<{model}>] {{",
            f"        const [result] = useSuspenseObservableQuery<{model}, {name}{generic}>({name}{pass_args});",
            "        return [result];",
            "    }",
            "",
            f"    static when(condition: boolean): ObservableQueryWhen<{name}, {model}{generic}> {{",
            f"        return new ObservableQueryWhen<{name}, {model}{generic}>({name}, condition);",
            "    }",
        ]
    result = f"[QueryResultWithState<{model}>, {perform}, SetSorting]"
    return [
        f"    static use({decl or ''}): {result} {{",
        f"        return useQuery<{model}, {name}{generic}>({name}{pass_args});",
        "    }",
        "",
        f"    static useSuspense({decl or ''}): {result} {{",
        f"        return useSuspenseQuery<{model}, {name}{generic}>({name}{pass_args});",
        "    }",
        "",
        f"    static when(condition: boolean): QueryWhen<{name}, {model}{generic}> {{",
        f"        return new QueryWhen<{name}, {model}{generic}>({name}, condition);",
        "    }",
    ]


def render_query(descriptor: QueryDescriptor, layout: Layout, folder: str, segments_to_skip: int) -> str:
    """The TypeScript of a query: sorting helpers, parameters, validator and ``QueryFor``/``ObservableQueryFor``."""
    name = descriptor.name
    many = descriptor.is_enumerable
    observable = descriptor.is_observable
    leaf = descriptor.result_shape.leaf
    model_map = map_shape(leaf)
    model = model_map.ts
    model_type = f"{model}[]" if many else model
    sort_fields = [camel(f.name) for f in fields_of(leaf.type)] if leaf.kind == "model" else []
    parameters = query_parameters(descriptor)
    params = [_property(p) for p in parameters]
    rules = rules_for(parameters)
    http = _HTTP_METHODS.get(descriptor.options.http_method)
    location = descriptor.location(segments_to_skip)
    part = descriptor.read_model.full_name if descriptor.read_model is not None else descriptor.container

    lines = _query_imports(many, observable, bool(sort_fields), bool(rules), http)
    lines += import_lines([model_map, *(p.mapping for p in params)], folder, layout)
    lines += [""]
    if many:
        sorting = "SortingActionsForObservableQuery" if observable else "SortingActionsForQuery"
        lines += _sort_classes(name, model_type, sort_fields, sorting)
    if params:
        lines += [*_doc_block(descriptor.doc), f"export interface {name}Parameters {{"]
        for p in params:
            lines += [*_doc_member(p.doc), f"    {p.camel}{'' if p.field.required else '?'}: {p.ts};"]
        lines += ["}", ""]
        lines += _validator(name, rules, f"QueryValidator<{name}Parameters>")
    else:
        lines += _validator(name, rules, "QueryValidator<object>")
    base = "ObservableQueryFor" if observable else "QueryFor"
    generics = f"{model_type}, {name}Parameters" if params else model_type
    lines += [
        *_doc_block(descriptor.doc),
        f"export class {name} extends {base}<{generics}> {{",
        "    static readonly sliceLocation: ArcSliceLocation = "
        f"new ArcSliceLocation('{location.module}', '{location.feature}', '{location.slice}');",
        "    static readonly part: PartIdentity = new PartIdentity("
        f"'{part}', '{location.module}', '{location.feature}', '{location.slice}');",
        f"    readonly route: string = '{descriptor.route}';",
        f"    readonly queryName: string = '{descriptor.fully_qualified_name}';",
    ]
    if rules:
        lines.append(f"    readonly validation: QueryValidator = new {name}Validator();")
    lines += [
        f"    readonly treatWarningsAsErrors: boolean = {_bool(descriptor.options.treat_warnings_as_errors)};",
        f"    readonly roles: string[] = [{_roles(descriptor.authorization.roles)}];",
    ]
    if many:
        lines += [
            f"    readonly defaultValue: {model}[] = [];",
            f"    private readonly _sortBy: {name}SortBy;",
            f"    private static readonly _sortBy: {name}SortByWithoutQuery = new {name}SortByWithoutQuery();",
        ]
    else:
        lines += [f"    readonly defaultValue: {model} = {{}} as {model};"]
    lines += ["", "    constructor() {", f"        super({model_map.ctor}, {_bool(many)});"]
    if many:
        lines.append(f"        this._sortBy = new {name}SortBy(this);")
    if http:
        lines.append(f"        this.setHttpMethod(QueryHttpMethod.{http});")
    lines += ["    }", "", "    get requiredRequestParameters(): string[] {", "        return ["]
    lines += [f"            '{p.camel}'," for p in sorted(params, key=lambda p: p.camel) if p.field.required]
    lines += ["        ];", "    }", "", "    readonly parameterDescriptors: ParameterDescriptor[] = ["]
    lines += [
        f"        new ParameterDescriptor('{p.camel}', {p.mapping.ctor}, {_bool(p.mapping.enumerable)}),"
        for p in params
    ]
    lines += ["    ];", ""]
    lines += [f"    {p.camel}!: {p.ts};" for p in params]
    if params:
        lines.append("")
    if many:
        lines += [
            f"    get sortBy(): {name}SortBy {{",
            "        return this._sortBy;",
            "    }",
            "",
            f"    static get sortBy(): {name}SortByWithoutQuery {{",
            "        return this._sortBy;",
            "    }",
            "",
        ]
    lines += _use_methods(name, model, many, observable, bool(params))
    lines.append("}")
    return _join(lines)


# -- types ------------------------------------------------------------------------------------------------------


def render_model(cls: type, layout: Layout, folder: str, doc: str | None = None) -> str:
    """The TypeScript class of a model, with ``@field`` decorators so results hydrate into instances."""
    name = type_name(cls)
    props = [_property(f) for f in fields_of(cls)]
    lines = [NOTICE]
    if props:
        lines.append("import { field } from '@cratis/fundamentals';")
    lines += import_lines([p.mapping for p in props], folder, layout, exclude=name)
    lines += ["", *_doc_block(doc), f"export class {name} {{"]
    for p in props:
        decorator = f"    @field({p.mapping.ctor}, true)" if p.mapping.enumerable else f"    @field({p.mapping.ctor})"
        mark = "?" if p.field.shape.nullable else "!"
        lines += [*_doc_member(p.doc), decorator, f"    {p.camel}{mark}: {p.ts};"]
    lines.append("}")
    return _join(lines)


def _member_name(name: str) -> str:
    return camel(name.lower() if name.isupper() else name)


def _string_literal(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def render_enum(cls: type[enum.Enum], doc: str | None = None) -> str:
    """The TypeScript enum of a Python enum: numeric values for integer enums, string values otherwise."""
    numeric = enum_is_numeric(cls)
    lines = [NOTICE, *_doc_block(doc), f"export enum {type_name(cls)} {{"]
    for member in cls:
        value = str(member.value) if numeric else _string_literal(str(member.value))
        lines.append(f"    {_member_name(member.name)} = {value},")
    lines.append("}")
    return _join(lines)
