from __future__ import annotations

import asyncio
import inspect
import re
from collections.abc import Awaitable, Callable, Generator, Iterable, Iterator
from copy import copy, deepcopy
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Literal, TypedDict, TypeVar, cast, overload

from pypika_tortoise import Order, Query, Table

from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.connection import get_connection
from tortoise.exceptions import (
    ConfigurationError,
    DoesNotExist,
    FieldError,
    IncompleteInstanceError,
    IntegrityError,
    ObjectDoesNotExistError,
    OperationalError,
    ParamsError,
    ValidationError,
)
from tortoise.expressions import Expression
from tortoise.fields.base import Field
from tortoise.fields.data import IntField
from tortoise.fields.relational import (
    BackwardFKRelation,
    BackwardOneToOneRelation,
    ForeignKeyFieldInstance,
    ManyToManyFieldInstance,
    ManyToManyRelation,
    NoneAwaitable,
    OneToOneFieldInstance,
    ReverseRelation,
)
from tortoise.filters import get_filters_for_field
from tortoise.indexes import Index
from tortoise.manager import Manager
from tortoise.queryset import (
    BulkCreateQuery,
    BulkCreateReturningQuery,
    BulkUpdateQuery,
    ExistsQuery,
    Q,
    QuerySet,
    QuerySetSingle,
    RawSQLQuery,
)
from tortoise.router import router
from tortoise.signals import Signals
from tortoise.transactions import in_transaction

if TYPE_CHECKING:
    import sys

    if sys.version_info >= (3, 11):
        from typing import Self
    else:
        from typing_extensions import Self

    from pypika_tortoise.terms import Term

    from tortoise.filters import FilterInfoDict

    class FkSetterKwargs(TypedDict):
        _key: str
        relation_field: str
        to_field: str


MODEL = TypeVar("MODEL", bound="Model")
PRIMARY_KEY = TypeVar("PRIMARY_KEY")
EMPTY = object()


def get_together(meta: Model.Meta, together: str) -> tuple[tuple[str, ...], ...]:
    _together = getattr(meta, together, ())

    if _together and isinstance(_together, (list, tuple)) and isinstance(_together[0], str):
        _together = (_together,)

    # return without validation, validation will be done further in the code
    return _together


def prepare_default_ordering(meta: Model.Meta) -> tuple[tuple[str, Order], ...]:
    ordering_list = getattr(meta, "ordering", ())

    parsed_ordering = tuple(
        QuerySet._resolve_ordering_string(ordering) for ordering in ordering_list
    )

    return parsed_ordering


def _fk_setter(
    self: Model,
    value: Model | None,
    _key: str,
    relation_field: str,
    to_field: str,
) -> None:
    setattr(self, relation_field, getattr(value, to_field) if value else None)
    setattr(self, _key, value)


def _fk_getter(
    self: Model, _key: str, ftype: type[Model], relation_field: str, to_field: str
) -> Awaitable:
    try:
        return getattr(self, _key)
    except AttributeError:
        value = getattr(self, relation_field)
        if value is not None:
            return ftype.filter(**{to_field: value}).first()
        return NoneAwaitable


def _rfk_getter(
    self: Model, _key: str, ftype: type[Model], frelfield: str, from_field: str
) -> ReverseRelation:
    val = getattr(self, _key, None)
    if val is None:
        val = ReverseRelation(ftype, frelfield, self, from_field)
        setattr(self, _key, val)
    return val


def _ro2o_getter(
    self: Model, _key: str, ftype: type[Model], frelfield: str, from_field: str
) -> QuerySetSingle[Model | None]:
    if hasattr(self, _key):
        return getattr(self, _key)

    val = ftype.filter(**{frelfield: getattr(self, from_field)}).first()
    setattr(self, _key, val)
    return val


def _m2m_getter(
    self: Model, _key: str, field_object: ManyToManyFieldInstance
) -> ManyToManyRelation:
    val = getattr(self, _key, None)
    if val is None:
        val = ManyToManyRelation(self, field_object)
        setattr(self, _key, val)
    return val


def _get_comments(cls: type[Model]) -> dict[str, str]:
    """
    Get comments exactly before attributes

    It can be multiline comment. The placeholder "{model}" will be replaced with the name of the
    model class. We require that the comments are in #: (with a colon) format, so you can
    differentiate between private and public comments.

    :param cls: The class we need to extract comments from its source.
    :return: The dictionary of comments by field name
    """
    try:
        source = inspect.getsource(cls)
    except (AttributeError, TypeError, OSError):  # pragma: nocoverage
        return {}
    comments = {}

    for cls_ in reversed(cls.__mro__):
        if cls_ is object:
            continue
        matches = re.findall(r"((?:(?!\n|^)[^\w\n]*#:.*?\n)+?)[^\w\n]*(\w+)\s*[:=]", source)
        for match in matches:
            field_name = match[1]
            # Extract text
            comment = re.sub(r"(^\s*#:\s*|\s*$)", "", match[0], flags=re.MULTILINE)
            # Class name template
            comments[field_name] = comment.replace("{model}", cls_.__name__)

    return comments


class MetaInfo:
    __slots__ = (
        "_default_ordering",
        "_filters",
        "_inited",
        "_model",
        "_ordering_validated",
        "abstract",
        "app",
        "backward_fk_fields",
        "backward_o2o_fields",
        "basequery",
        "basequery_all_fields",
        "basetable",
        "constraints",
        "db_complex_fields",
        "db_default_db_columns",
        "db_default_fields",
        "db_fields",
        "db_native_fields",
        "db_pk_column",
        "db_table",
        "default_connection",
        "fetch_db_defaults",
        "fetch_fields",
        "fields",
        "fields_db_projection",
        "fields_db_projection_reverse",
        "fields_map",
        "filters",
        "fk_fields",
        "generated_db_fields",
        "indexes",
        "m2m_fields",
        "manager",
        "o2o_fields",
        "pk",
        "pk_attr",
        "schema",
        "table_description",
        "unique_together",
    )

    def __init__(self, meta: Model.Meta) -> None:
        self.abstract: bool = getattr(meta, "abstract", False)
        self.manager: Manager = getattr(meta, "manager", Manager())
        self.db_table: str = getattr(meta, "table", "")
        self.schema: str | None = getattr(meta, "schema", None)
        self.app: str | None = getattr(meta, "app", None)
        self.unique_together: tuple[tuple[str, ...], ...] = get_together(meta, "unique_together")
        self.constraints: tuple = tuple(getattr(meta, "constraints", ()))
        self.indexes: tuple[tuple[str, ...] | Index, ...] = get_together(meta, "indexes")
        self._default_ordering: tuple[tuple[str, Order], ...] = prepare_default_ordering(meta)
        self._ordering_validated: bool = False
        self.fields: set[str] = set()
        self.db_fields: set[str] = set()
        self.m2m_fields: set[str] = set()
        self.fk_fields: set[str] = set()
        self.o2o_fields: set[str] = set()
        self.backward_fk_fields: set[str] = set()
        self.backward_o2o_fields: set[str] = set()
        self.fetch_fields: set[str] = set()
        self.fields_db_projection: dict[str, str] = {}
        self.fields_db_projection_reverse: dict[str, str] = {}
        self._filters: dict[str, FilterInfoDict] = {}
        self.filters: dict[str, FilterInfoDict] = {}
        self.fields_map: dict[str, Field] = {}
        self._inited: bool = False
        self.default_connection: str | None = None
        self.basequery: Query = Query()
        self.basequery_all_fields: Query = Query()
        self.basetable: Table = Table("")
        self.pk_attr: str = getattr(meta, "pk_attr", "")
        self.generated_db_fields: tuple[str, ...] = None  # type: ignore
        self._model: type[Model] = None  # type: ignore
        self.table_description: str = getattr(meta, "table_description", "")
        self.pk: Field = None  # type: ignore
        self.db_pk_column: str = ""
        self.db_native_fields: list[tuple[str, str, Field]] = []
        self.db_default_fields: list[tuple[str, str, Field]] = []
        self.db_complex_fields: list[tuple[str, str, Field]] = []
        self.db_default_db_columns: tuple[str, ...] = ()
        self.fetch_db_defaults: bool = getattr(meta, "fetch_db_defaults", True)

    @property
    def full_name(self) -> str:
        return f"{self.app}.{self._model.__name__}"

    def add_field(self, name: str, value: Field) -> None:
        if name in self.fields_map:
            raise ConfigurationError(f"Field {name} already present in meta")
        value.model = self._model
        self.fields_map[name] = value
        value.model_field_name = name

        if value.has_db_field:
            self.fields_db_projection[name] = value.source_field or name

        if isinstance(value, ManyToManyFieldInstance):
            self.m2m_fields.add(name)
        elif isinstance(value, BackwardOneToOneRelation):
            self.backward_o2o_fields.add(name)
        elif isinstance(value, BackwardFKRelation):
            self.backward_fk_fields.add(name)

        field_filters = get_filters_for_field(
            field_name=name, field=value, source_field=value.source_field or name
        )
        self._filters.update(field_filters)
        self.finalise_fields()

    @property
    def db(self) -> BaseDBAsyncClient:
        if self.default_connection is None:
            raise ConfigurationError(
                f"default_connection for the model {self._model} cannot be None"
            )
        return get_connection(self.default_connection)

    @property
    def ordering(self) -> tuple[tuple[str, Order], ...]:
        if not self._ordering_validated:
            unknown_fields = {f for f, _ in self._default_ordering} - self.fields
            raise ConfigurationError(
                f"Unknown fields {','.join(unknown_fields)} in "
                f"default ordering for model {self._model.__name__}"
            )
        return self._default_ordering

    def get_filter(self, key: str) -> FilterInfoDict:
        return self.filters[key]

    def finalise_model(self) -> None:
        """
        Finalise the model after it had been fully loaded.
        """
        self.finalise_fields()
        self._generate_filters()
        self._generate_lazy_fk_m2m_fields()
        self._generate_db_fields()
        self._resolve_index_expressions()

    def _resolve_index_expressions(self) -> None:
        for index in self.indexes:
            if isinstance(index, Index):
                index.resolve_expressions(self._model)

    def finalise_fields(self) -> None:
        self.db_fields = set(self.fields_db_projection.values())
        self.fields = set(self.fields_map.keys())
        self.fields_db_projection_reverse = {
            value: key for key, value in self.fields_db_projection.items()
        }
        self.fetch_fields = (
            self.m2m_fields
            | self.backward_fk_fields
            | self.fk_fields
            | self.backward_o2o_fields
            | self.o2o_fields
        )

        generated_fields = [
            (field.source_field or field.model_field_name)
            for field in self.fields_map.values()
            if field.generated
        ]
        self.generated_db_fields = tuple(generated_fields)

        db_default_cols = [
            (field.source_field or field.model_field_name)
            for field in self.fields_map.values()
            if field.has_db_default() and not field.generated
        ]
        self.db_default_db_columns = tuple(db_default_cols)

        self._ordering_validated = True
        for field_name, _ in self._default_ordering:
            if field_name.split("__")[0] not in self.fields:
                self._ordering_validated = False
                break

    def _generate_lazy_fk_m2m_fields(self) -> None:
        # Create lazy FK fields on model.
        for key in self.fk_fields:
            _key = f"_{key}"
            fk_field_object: ForeignKeyFieldInstance = self.fields_map[key]  # type: ignore
            relation_field = cast(str, fk_field_object.source_field)
            to_field = fk_field_object.to_field_instance.model_field_name
            property_kwargs: FkSetterKwargs = {
                "_key": _key,
                "relation_field": relation_field,
                "to_field": to_field,
            }
            setattr(
                self._model,
                key,
                property(
                    partial(
                        _fk_getter,
                        ftype=fk_field_object.related_model,
                        **property_kwargs,
                    ),
                    partial(
                        _fk_setter,
                        **property_kwargs,
                    ),
                    partial(
                        _fk_setter,
                        value=None,
                        **property_kwargs,
                    ),
                ),
            )

        # Create lazy reverse FK fields on model.
        for key in self.backward_fk_fields:
            _key = f"_{key}"
            backward_fk_field_object: BackwardFKRelation = self.fields_map[key]  # type: ignore
            setattr(
                self._model,
                key,
                property(
                    partial(
                        _rfk_getter,
                        _key=_key,
                        ftype=backward_fk_field_object.related_model,
                        frelfield=backward_fk_field_object.relation_field,
                        from_field=backward_fk_field_object.to_field_instance.model_field_name,
                    )
                ),
            )

        # Create lazy one to one fields on model.
        for key in self.o2o_fields:
            _key = f"_{key}"
            o2o_field_object = cast(OneToOneFieldInstance, self.fields_map[key])
            relation_field = cast(str, o2o_field_object.source_field)
            to_field = o2o_field_object.to_field_instance.model_field_name
            property_kwargs = {
                "_key": _key,
                "relation_field": relation_field,
                "to_field": to_field,
            }
            setattr(
                self._model,
                key,
                property(
                    partial(
                        _fk_getter,
                        ftype=o2o_field_object.related_model,
                        **property_kwargs,
                    ),
                    partial(
                        _fk_setter,
                        **property_kwargs,
                    ),
                    partial(
                        _fk_setter,
                        value=None,
                        **property_kwargs,
                    ),
                ),
            )

        # Create lazy reverse one to one fields on model.
        for key in self.backward_o2o_fields:
            _key = f"_{key}"
            backward_o2o_field_object: BackwardOneToOneRelation = self.fields_map[  # type: ignore
                key
            ]
            setattr(
                self._model,
                key,
                property(
                    partial(
                        _ro2o_getter,
                        _key=_key,
                        ftype=backward_o2o_field_object.related_model,
                        frelfield=backward_o2o_field_object.relation_field,
                        from_field=backward_o2o_field_object.to_field_instance.model_field_name,
                    ),
                ),
            )

        # Create lazy M2M fields on model.
        for key in self.m2m_fields:
            _key = f"_{key}"
            field_object = cast(ManyToManyFieldInstance, self.fields_map[key])
            setattr(
                self._model,
                key,
                property(partial(_m2m_getter, _key=_key, field_object=field_object)),
            )

    def _generate_db_fields(self) -> None:
        self.db_default_fields.clear()
        self.db_complex_fields.clear()
        self.db_native_fields.clear()

        for key in self.db_fields:
            model_field = self.fields_db_projection_reverse[key]
            field = self.fields_map[model_field]

            is_native_field_type = field.field_type in self.db.executor_class.DB_NATIVE
            default_converter = field.__class__.to_python_value is Field.to_python_value

            if is_native_field_type and (default_converter or field.skip_to_python_if_native):
                self.db_native_fields.append((key, model_field, field))
            elif default_converter:
                self.db_default_fields.append((key, model_field, field))
            else:
                self.db_complex_fields.append((key, model_field, field))

    def _generate_filters(self) -> None:
        get_overridden_filter_func = self.db.executor_class.get_overridden_filter_func
        for key, filter_info in self._filters.items():
            overridden_operator = get_overridden_filter_func(
                filter_func=filter_info["operator"], filter_info=filter_info
            )
            if overridden_operator:
                filter_info = copy(filter_info)
                filter_info["operator"] = overridden_operator
            self.filters[key] = filter_info


class ModelMeta(type):
    __slots__ = ()

    def __new__(cls, name: str, bases: tuple[type, ...], attrs: dict[str, Any]) -> ModelMeta:
        fields_db_projection: dict[str, str] = {}
        meta_class: Model.Meta = attrs.get("Meta", type("Meta", (), {}))
        pk_attr: str = "id"

        # Start searching for fields in the base classes.
        inherited_attrs: dict = {}
        for base in bases:
            cls._search_for_field_attributes(base, inherited_attrs)
        if inherited_attrs:
            # Ensure that the inherited fields are before the defined ones.
            attrs = {**inherited_attrs, **attrs}
        is_abstract = getattr(meta_class, "abstract", False)
        if name != "Model":
            attrs, pk_attr = cls._parse_custom_pk(attrs, pk_attr, name, is_abstract)
        fields_map, filters, fk_fields, m2m_fields, o2o_fields = cls._dispatch_fields(
            attrs, fields_db_projection, is_abstract
        )
        if name != "Model":
            cls._check_field_name_conflicts(fields_map, name)

        # Clean the class attributes
        for slot in fields_map:
            attrs.pop(slot, None)
        attrs["_meta"] = meta = cls.build_meta(
            meta_class,
            fields_map,
            fields_db_projection,
            filters,
            fk_fields,
            o2o_fields,
            m2m_fields,
            pk_attr,
        )

        # Inherit the default ordering from an abstract base model when the
        # subclass's own Meta does not define one (#2046).
        if not hasattr(meta_class, "ordering"):
            for base in bases:
                base_meta = getattr(base, "_meta", None)
                if base_meta is not None and base_meta._default_ordering:
                    meta._default_ordering = base_meta._default_ordering
                    break

        new_class = super().__new__(cls, name, bases, attrs)
        for field in meta.fields_map.values():
            field.model = new_class  # type: ignore

        if not attrs.get("_no_comments"):
            for fname, comment in _get_comments(new_class).items():  # type: ignore
                if fname in fields_map:
                    fields_map[fname].docstring = comment
                    if fields_map[fname].description is None:
                        fields_map[fname].description = comment.split("\n")[0]

        if new_class.__doc__ and not meta.table_description:
            meta.table_description = inspect.cleandoc(new_class.__doc__).split("\n")[0]
        for value in attrs.values():
            if isinstance(value, Manager):
                value._model = new_class
        meta._model = new_class  # type: ignore
        meta.manager._model = new_class
        meta.finalise_fields()
        return new_class

    @classmethod
    def _search_for_field_attributes(cls, base: type, attrs: dict) -> None:
        """
        Searching for class attributes of type fields.Field
        in the given class.

        If an attribute of the class is an instance of fields.Field,
        then it will be added to the fields dict. But only, if the
        key is not already in the dict. So derived classes have a higher
        precedence. Multiple Inheritance is supported from left to right.

        After checking the given class, the function will look into
        the classes according to the MRO (method resolution order).

        The MRO is 'natural' order, in which python traverses methods and
        fields. For more information on the magic behind check out:
        `The Python 2.3 Method Resolution Order
        <https://www.python.org/download/releases/2.3/mro/>`_.
        """
        for parent in base.__mro__[1:]:
            # Searching for Field attributes in the class hierarchy
            cls._search_for_field_attributes(parent, attrs)
        if meta := getattr(base, "_meta", None):
            # For abstract classes
            # Copy so concrete subclasses do not share (and mutate) the same Field
            for key, value in meta.fields_map.items():
                attrs[key] = copy(value)
            # For abstract classes manager
            for key, value in base.__dict__.items():
                if isinstance(value, Manager) and key not in attrs:
                    attrs[key] = value.__class__()
        else:
            # For mixin classes
            for key, value in base.__dict__.items():
                if isinstance(value, Field) and key not in attrs:
                    attrs[key] = copy(value)

    @staticmethod
    def _parse_custom_pk(attrs: dict, pk_attr: str, name: str, is_abstract) -> tuple[dict, str]:
        custom_pk_present = False
        for key, value in attrs.items():
            if isinstance(value, Field) and value.pk:
                if custom_pk_present:
                    raise ConfigurationError(
                        f"Can't create model {name} with two primary keys,"
                        " only single primary key is supported"
                    )
                if value.generated and not value.allows_generated:
                    raise ConfigurationError(
                        f"Field '{key}' ({value.__class__.__name__}) can't be DB-generated"
                    )
                custom_pk_present = True
                pk_attr = key

        if not custom_pk_present and not is_abstract:
            if "id" not in attrs:
                attrs = {"id": IntField(primary_key=True), **attrs}

            if not isinstance(attrs["id"], Field) or not attrs["id"].pk:
                raise ConfigurationError(
                    f"Can't create model {name} without explicit primary key if field 'id'"
                    " already present"
                )
        return attrs, pk_attr

    @staticmethod
    def _dispatch_fields(
        attrs: dict, fields_db_projection: dict, is_abstract: bool
    ) -> tuple[
        dict[str, Field],
        dict[str, FilterInfoDict],
        set[str],
        set[str],
        set[str],
    ]:
        fields_map: dict[str, Field] = {}
        filters: dict[str, FilterInfoDict] = {}
        fk_fields: set[str] = set()
        m2m_fields: set[str] = set()
        o2o_fields: set[str] = set()
        for key, value in attrs.items():
            if isinstance(value, Field):
                if is_abstract:
                    value = deepcopy(value)

                field = fields_map[key] = value
                value.model_field_name = key

                if isinstance(value, OneToOneFieldInstance):
                    o2o_fields.add(key)
                elif isinstance(value, ForeignKeyFieldInstance):
                    fk_fields.add(key)
                elif isinstance(value, ManyToManyFieldInstance):
                    m2m_fields.add(key)
                else:
                    source_field = fields_db_projection[key] = value.source_field or key
                    filters.update(
                        get_filters_for_field(
                            field_name=key, field=field, source_field=source_field
                        )
                    )
                    if value.pk:
                        filters.update(
                            get_filters_for_field(
                                field_name="pk", field=field, source_field=source_field
                            )
                        )
        return (fields_map, filters, fk_fields, m2m_fields, o2o_fields)

    @staticmethod
    def _check_field_name_conflicts(fields_map: dict[str, Field], name: str) -> None:
        reserved_names = {key for key in Model.__dict__ if not key.startswith("__")}
        reserved_names.update(key for key in ModelMeta.__dict__ if not key.startswith("__"))
        conflicts = sorted(set(fields_map).intersection(reserved_names))
        if conflicts:
            conflict_list = ", ".join(conflicts)
            raise ConfigurationError(
                f"Model {name} has field name(s) that conflict with default Model attributes: "
                f"{conflict_list}"
            )

    @staticmethod
    def build_meta(
        meta_class: Model.Meta,
        fields_map: dict[str, Field],
        fields_db_projection: dict[str, str],
        filters: dict[str, FilterInfoDict],
        fk_fields: set[str],
        o2o_fields: set[str],
        m2m_fields: set[str],
        pk_attr: str,
    ) -> MetaInfo:
        meta = MetaInfo(meta_class)
        meta.fields_map = fields_map
        meta.fields_db_projection = fields_db_projection
        meta._filters = filters
        meta.fk_fields = fk_fields
        meta.o2o_fields = o2o_fields
        meta.m2m_fields = m2m_fields
        meta.pk_attr = pk_attr
        if pk_field := fields_map.get(pk_attr):
            meta.pk = pk_field
            if pk_field.source_field:
                meta.db_pk_column = pk_field.source_field
            elif isinstance(pk_field, OneToOneFieldInstance):
                meta.db_pk_column = f"{pk_attr}_id"
            else:
                meta.db_pk_column = pk_attr
        meta._inited = False
        if not fields_map:
            meta.abstract = True
        return meta

    def __getitem__(cls: type[MODEL], key: Any) -> QuerySetSingle[MODEL]:  # type: ignore[misc]
        return cls._getbypk(key)  # type: ignore


class Model(metaclass=ModelMeta):
    """
    Base class for all Tortoise ORM Models.
    """

    # I don' like this here, but it makes auto completion and static analysis much happier
    _meta = MetaInfo(None)  # type: ignore
    _listeners: ClassVar[dict[Signals, dict[type[MODEL], list[Callable]]]] = {  # type: ignore
        Signals.pre_save: {},
        Signals.post_save: {},
        Signals.pre_delete: {},
        Signals.post_delete: {},
    }

    def __init__(self, **kwargs: Any) -> None:
        # self._meta is a very common attribute lookup, lets cache it.
        meta = self._meta
        self._partial = False
        self._saved_in_db = False
        self._custom_generated_pk = False
        self._await_when_save: dict[str, Callable[[], Awaitable[Any]]] = {}

        # pk is a query/instance alias, not a field; silently dropping a real value would
        # hide a mistake, so reject it. pk=None means "let the database generate one".
        if kwargs.get("pk") is not None:
            raise TypeError(
                f"{type(self).__name__}() got an unexpected keyword argument 'pk': "
                f"pk is an alias of the primary key in queries, pass {meta.pk_attr}=... instead"
            )

        # Assign defaults for missing fields
        for key in meta.fields.difference(self._set_kwargs(kwargs)):
            field_object = meta.fields_map[key]
            field_default = field_object.default
            if inspect.iscoroutinefunction(field_default):
                self._await_when_save[key] = field_default
            elif callable(field_default):
                setattr(self, key, field_default())
            else:
                default = field_object.default
                if default is not None:
                    if isinstance(default, (int, float, str, bool, bytes)):
                        setattr(self, key, default)
                    else:
                        setattr(self, key, deepcopy(default))
                elif field_object.has_db_default():
                    setattr(self, key, field_object.get_db_default_value())
                else:
                    setattr(self, key, None)

    def __setattr__(self, key, value) -> None:
        # set field value override async default function
        if hasattr(self, "_await_when_save"):
            self._await_when_save.pop(key, None)
        if key in self._meta.fk_fields or key in self._meta.o2o_fields:
            self._validate_relation_type(key, value)
        super().__setattr__(key, value)

    def _set_kwargs(self, kwargs: dict) -> set[str]:
        meta = self._meta

        # Assign values and do type conversions
        passed_fields = {*kwargs.keys()} | meta.fetch_fields

        for key, value in kwargs.items():
            if key in meta.fk_fields or key in meta.o2o_fields:
                if value and not value._saved_in_db:
                    raise OperationalError(
                        f"You should first call .save() on {value} before referring to it"
                    )
                setattr(self, key, value)
                passed_fields.add(meta.fields_map[key].source_field)
            elif key in meta.fields_db_projection:
                field_object = meta.fields_map[key]
                if field_object.pk and field_object.generated:
                    self._custom_generated_pk = True
                if value is None and not field_object.null:
                    raise ValueError(f"{key} is non nullable field, but null was passed")
                # Constructor values are user input, not values read from the database.
                # DatetimeField uses this hook to interpret naive inputs in the configured
                # timezone while keeping database-loaded naive values normalized as UTC.
                input_converter = getattr(
                    field_object, "to_python_value_for_input", field_object.to_python_value
                )
                setattr(self, key, input_converter(value))
            elif key in meta.backward_fk_fields:
                raise ConfigurationError(
                    "You can't set backward relations through init, change related model instead"
                )
            elif key in meta.backward_o2o_fields:
                raise ConfigurationError(
                    "You can't set backward one to one relations through init,"
                    " change related model instead"
                )
            elif key in meta.m2m_fields:
                raise ConfigurationError(
                    "You can't set m2m relations through init, use m2m_manager instead"
                )

        return passed_fields

    @classmethod
    def get_table(cls) -> Table:
        """Return a PyPika table for this model."""
        return Table(name=cls._meta.db_table, schema=cls._meta.schema)

    @classmethod
    def _init_from_db(cls: type[Self], **kwargs: Any) -> Self:
        self = cls.__new__(cls)
        self._partial = False
        self._saved_in_db = True
        self._custom_generated_pk = self._meta.db_pk_column not in self._meta.generated_db_fields
        self._await_when_save = {}

        meta = self._meta
        _setattr = object.__setattr__  # bypass __setattr__ override for performance
        try:
            # This is like so for performance reasons.
            #  We want to avoid conditionals and calling .to_python_value()
            # Native fields are fields that are already converted to/from python to DB type
            #  by the DB driver
            for key, model_field, _field in meta.db_native_fields:
                _setattr(self, model_field, kwargs[key])
            # Fields that don't override .to_python_value() are converted without a call
            #  as we already know what we will be doing.
            for key, model_field, field in meta.db_default_fields:
                if (value := kwargs[key]) is not None:
                    value = field.field_type(value)
                _setattr(self, model_field, value)
            # These fields need manual .to_python_value()
            for key, model_field, field in meta.db_complex_fields:
                _setattr(self, model_field, field.to_python_value(kwargs[key]))
        except KeyError:
            # Partial model (.only() query) — slower but correct fallback
            self._partial = True
            native_keys = {k for k, _, _ in meta.db_native_fields}
            default_keys = {k for k, _, _ in meta.db_default_fields}
            for key, value in kwargs.items():
                if key not in meta.fields_map:
                    continue
                field = meta.fields_map[key]
                if key not in native_keys:
                    if key in default_keys:
                        if value is not None:
                            value = field.field_type(value)
                    else:
                        value = field.to_python_value(value)
                model_field = meta.fields_db_projection_reverse.get(key, key)
                _setattr(self, model_field, value)

        return self

    def __str__(self) -> str:
        return f"<{self.__class__.__name__}>"

    def __repr__(self) -> str:
        if self.pk:
            return f"<{self.__class__.__name__}: {self.pk}>"
        return f"<{self.__class__.__name__}>"

    def __hash__(self) -> int:
        if self.pk is None:
            raise TypeError("Model instances without id are unhashable")
        return hash(self.pk)

    def __iter__(self) -> Iterator[tuple[str, Any]]:
        for field in self._meta.fields_db_projection:
            yield field, getattr(self, field)

    def __eq__(self, other: object) -> bool:
        if self is other:
            return True
        self_type = type(self)
        if not isinstance(other, self_type):
            return NotImplemented  # defer to other.__eq__ (Python's comparison protocol)
        if type(other) is not self_type:
            return False
        pk = self.pk
        return pk is not None and pk == other.pk

    def _get_pk_val(self) -> Any:
        return getattr(self, self._meta.pk_attr, None)

    def _set_pk_val(self, value: Any) -> None:
        setattr(self, self._meta.pk_attr, value)

    pk = property(_get_pk_val, _set_pk_val)
    """
    Alias to the models Primary Key.
    Can be used as a field name when doing filtering e.g. ``.filter(pk=...)`` etc...
    """

    @classmethod
    def _validate_relation_type(cls, field_key: str, value: Model | None) -> None:
        if value is None:
            return

        field = cls._meta.fields_map[field_key]
        if not isinstance(field, (OneToOneFieldInstance, ForeignKeyFieldInstance)):
            raise FieldError(
                f"Field '{field_key}' must be a OneToOne or ForeignKey relation, "
                f"got {type(field).__name__}"
            )

        expected_model = field.related_model
        received_model = type(value)
        if received_model is not expected_model:
            raise ValidationError(
                f"Invalid type for relationship field '{field_key}'. "
                f"Expected model type '{expected_model.__name__}', but got '{received_model.__name__}'. "
                "Make sure you're using the correct model class for this relationship."
            )

    @classmethod
    async def _getbypk(cls: type[Self], key: Any) -> Self:
        try:
            return await cls.get(pk=key)
        except (DoesNotExist, ValueError) as e:
            raise ObjectDoesNotExistError(cls, cls._meta.pk_attr, key) from e

    def clone(self: Self, pk: Any = EMPTY) -> Self:
        """
        Create a new clone of the object that when you do a ``.save()`` will create a new record.

        :param pk: An optionally required value if the model doesn't generate its own primary key.
            Any value you specify here will always be used.
        :return: A copy of the current object without primary key information. Fetched backward
            and many-to-many relations are not copied.
        :raises ParamsError: If pk is required but not provided.
        """
        obj = copy(self)
        obj._saved_in_db = False
        obj._await_when_save = copy(self._await_when_save)
        # Backward and many-to-many relations are cached on the instance and stay bound to it,
        # so the clone must not share them with the original.
        meta = self._meta
        for name in meta.backward_fk_fields | meta.backward_o2o_fields | meta.m2m_fields:
            obj.__dict__.pop(f"_{name}", None)
        if pk is not EMPTY:
            obj.pk = pk
            obj._custom_generated_pk = pk is not None and bool(self._meta.pk.generated)
        else:
            obj.pk = None
            obj._custom_generated_pk = False
            pk_field: Field = self._meta.pk
            if not pk_field.generated:
                if (default := pk_field.default) is None:
                    raise ParamsError(
                        f"{self._meta.full_name} requires explicit primary key. Please use .clone(pk=<value>)"
                    )
                if inspect.iscoroutinefunction(default):
                    obj._await_when_save[obj._meta.pk_attr] = default
                else:
                    obj.pk = default() if callable(default) else deepcopy(default)
        return obj

    @classmethod
    def construct(cls: type[Self], _saved_in_db: bool = False, **kwargs: Any) -> Self:
        """
        Create a model instance without validation, DB checks, or FK restrictions.

        This creates a "detached" instance that has the right shape for reading
        attributes and iterating relations, but is not part of the ORM lifecycle.
        Useful for unit testing and serialization without a database connection.

        Unlike ``__init__``, this method:
        - Does NOT validate field values (nullability, type checks)
        - Does NOT require FK objects to be saved to the database
        - Does NOT prevent setting backward FK, backward O2O, or M2M fields
        - Does NOT call ``to_python_value`` on data fields
        - Skips async defaults (sets them to ``None``)

        Backward FK and M2M fields are wrapped in ``ReverseRelation`` and
        ``ManyToManyRelation`` respectively with ``_fetched=True`` so that
        iteration, ``len()``, ``in``, and ``bool()`` work without raising
        ``NoValuesFetched``.

        Example::

            tournament = Tournament.construct(id=1, name="Test")
            event = Event.construct(
                name="Game",
                tournament=tournament,
                participants=[
                    Team.construct(id=1, name="Team A"),
                    Team.construct(id=2, name="Team B"),
                ],
            )
            assert event.tournament.name == "Test"
            assert event.tournament_id == 1
            assert len(event.participants) == 2

        :param _saved_in_db: Whether to mark the instance as saved in DB.
            Defaults to ``False``.
        :param kwargs: Field values to set on the instance.
        :return: A new model instance with the given field values.
        """
        self = cls.__new__(cls)
        meta = self._meta
        _setattr = object.__setattr__

        _setattr(self, "_partial", False)
        _setattr(self, "_saved_in_db", _saved_in_db)
        _setattr(self, "_custom_generated_pk", False)
        _setattr(self, "_await_when_save", {})

        # Track source fields that are auto-populated from FK/O2O objects
        # so that the default-setting loop doesn't overwrite them with None.
        populated_source_fields: set[str] = set()

        for key, value in kwargs.items():
            if key in meta.backward_fk_fields:
                # Backward FK: wrap in ReverseRelation with _fetched=True
                backward_fk: BackwardFKRelation = meta.fields_map[key]  # type: ignore
                rel = ReverseRelation(
                    backward_fk.related_model,
                    backward_fk.relation_field,
                    self,
                    backward_fk.to_field_instance.model_field_name,
                )
                rel._fetched = True
                rel.related_objects = list(value)
                _setattr(self, f"_{key}", rel)
            elif key in meta.m2m_fields:
                # M2M: wrap in ManyToManyRelation with _fetched=True
                field_object: ManyToManyFieldInstance = meta.fields_map[key]  # type: ignore
                m2m_rel = ManyToManyRelation(self, field_object)
                m2m_rel._fetched = True
                m2m_rel.related_objects = list(value)
                _setattr(self, f"_{key}", m2m_rel)
            elif key in meta.backward_o2o_fields:
                # Backward O2O: store at _{key} for property getter
                _setattr(self, f"_{key}", value)
            elif key in meta.fk_fields or key in meta.o2o_fields:
                # FK/O2O: store at _{key} for property getter, also set source field
                _setattr(self, f"_{key}", value)
                fk_field = meta.fields_map[key]
                to_field_instance = getattr(fk_field, "to_field_instance", None)
                if to_field_instance is not None:
                    source_field = fk_field.source_field
                    if source_field is not None:
                        if value is not None:
                            value = getattr(value, to_field_instance.model_field_name, None)
                        _setattr(self, source_field, value)
                        populated_source_fields.add(source_field)
            else:
                # Data fields, source fields, or unknown fields: store directly
                _setattr(self, key, value)

        # Set defaults for unprovided non-relational fields
        for key in meta.fields.difference(kwargs.keys()):
            if key in meta.fetch_fields:
                continue
            if key in populated_source_fields:
                continue
            default_field = meta.fields_map[key]
            field_default = default_field.default
            if inspect.iscoroutinefunction(field_default):
                # Async defaults are skipped in construct() since it is synchronous
                _setattr(self, key, None)
            elif callable(field_default):
                _setattr(self, key, field_default())
            elif field_default is not None:
                _setattr(self, key, field_default)
            elif default_field.has_db_default():
                _setattr(self, key, default_field.get_db_default_value())
            else:
                _setattr(self, key, None)

        return self

    def update_from_dict(self: Self, data: dict[str, Any]) -> Self:
        """
        Updates the current model with the provided dict.
        This can allow mass-updating a model from a dict, also ensuring that datatype conversions happen.

        This will ignore any extra fields, and NOT update the model with them,
        but will raise errors on bad types or updating Many-instance relations.

        :param data: The parameters you want to update in a dict format
        :return: The current model instance

        :raises ConfigurationError: When attempting to update a remote instance
            (e.g. a reverse ForeignKey or ManyToMany relation)
        :raises ValueError: When a passed parameter is not type compatible
        """
        self._set_kwargs(data)
        return self

    @classmethod
    def register_listener(cls, signal: Signals, listener: Callable) -> None:
        """
        Register listener to current model class for special Signal.

        :param signal: one of tortoise.signals.Signals
        :param listener: callable listener

        :raises ConfigurationError: When listener is not callable
        """
        if not callable(listener):
            raise ConfigurationError("Signal listener must be callable!")
        cls_listeners = cls._listeners.get(signal).setdefault(cls, [])  # type:ignore
        if listener not in cls_listeners:
            cls_listeners.append(listener)

    async def _set_async_default_field(self) -> None:
        """retrieve value from field's async default value"""
        if hasattr(self, "_await_when_save"):
            for k, v in self._await_when_save.copy().items():
                setattr(self, k, await v())
            self._await_when_save = {}

    async def _wait_for_listeners(self, signal: Signals, *listener_args) -> None:
        cls_listeners = self._listeners.get(signal, {}).get(self.__class__, [])
        listeners = [listener(self.__class__, self, *listener_args) for listener in cls_listeners]
        await asyncio.gather(*listeners)

    async def _pre_delete(self, using_db: BaseDBAsyncClient | None = None) -> None:
        await self._wait_for_listeners(Signals.pre_delete, using_db)

    async def _post_delete(self, using_db: BaseDBAsyncClient | None = None) -> None:
        await self._wait_for_listeners(Signals.post_delete, using_db)

    async def _pre_save(
        self,
        using_db: BaseDBAsyncClient | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        await self._wait_for_listeners(Signals.pre_save, using_db, update_fields)

    async def _post_save(
        self,
        using_db: BaseDBAsyncClient | None = None,
        created: bool = False,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        await self._wait_for_listeners(Signals.post_save, created, using_db, update_fields)

    async def save(
        self,
        using_db: BaseDBAsyncClient | None = None,
        update_fields: Iterable[str] | None = None,
        force_create: bool = False,
        force_update: bool = False,
    ) -> None:
        """
        Creates/Updates the current model object.

        :param update_fields: If provided, it should be a tuple/list of fields by name.

            This is the subset of fields that should be updated.
            If the object needs to be created ``update_fields`` will be ignored.
        :param using_db: Specific DB connection to use instead of default bound
        :param force_create: Forces creation of the record
        :param force_update: Forces updating of the record

        :raises IncompleteInstanceError: If the model is partial and the fields are not available for persistence.
        :raises IntegrityError: If the model can't be created or updated (specifically if force_create or force_update has been set)
        :raises OperationalError: If update_fields include pk field.
        """
        await self._set_async_default_field()
        db = using_db or self._choose_db(True)
        executor = db.executor_class(model=self.__class__, db=db)
        if self._partial:
            if update_fields:
                for field in update_fields:
                    if not hasattr(self, self._meta.pk_attr):
                        raise IncompleteInstanceError(
                            f"{self.__class__.__name__} is a partial model without primary key fetchd. Partial update not available"
                        )
                    if not hasattr(self, field):
                        raise IncompleteInstanceError(
                            f"{self.__class__.__name__} is a partial model, field '{field}' is not available"
                        )
            else:
                raise IncompleteInstanceError(
                    f"{self.__class__.__name__} is a partial model, can only be saved with the relevant update_field provided"
                )
        await self._pre_save(db, update_fields)

        if force_create:
            await executor.execute_insert(self)
            created = True
        elif force_update:
            rows = await executor.execute_update(self, update_fields)
            if rows == 0:
                raise IntegrityError(f"Can't update object that doesn't exist. PK: {self.pk}")
            created = False
        else:
            if self._saved_in_db or update_fields:
                if self.pk is None:
                    await executor.execute_insert(self)
                    created = True
                else:
                    await executor.execute_update(self, update_fields)
                    created = False
            else:
                # TODO: Do a merge/upsert operation here instead. Let the executor determine an optimal strategy for each DB engine.
                await executor.execute_insert(self)
                created = True

        self._saved_in_db = True
        await self._post_save(db, created, update_fields)

    async def delete(self, using_db: BaseDBAsyncClient | None = None) -> None:
        """
        Deletes the current model object.

        :param using_db: Specific DB connection to use instead of default bound

        :raises OperationalError: If object has never been persisted.
        """
        db = using_db or self._choose_db(True)
        if not self._saved_in_db:
            raise OperationalError("Can't delete unpersisted record")
        await self._pre_delete(db)
        await db.executor_class(model=self.__class__, db=db).execute_delete(self)
        await self._post_delete(db)

    async def fetch_related(self, *args: Any, using_db: BaseDBAsyncClient | None = None) -> None:
        """
        Fetch related fields.

        .. code-block:: python3

            User.fetch_related("emails", "manager")

        :param args: The related fields that should be fetched.
        :param using_db: Specific DB connection to use instead of default bound
        """
        db = using_db or self._choose_db()
        await db.executor_class(model=self.__class__, db=db).fetch_for_list([self], *args)

    async def refresh_from_db(
        self,
        fields: Iterable[str] | None = None,
        using_db: BaseDBAsyncClient | None = None,
    ) -> None:
        """
        Refresh latest data from db. When this method is called without arguments
        all db fields of the model are updated to the values currently present in the database.

        .. code-block:: python3

            user.refresh_from_db(fields=['name'])

        :param fields: An iterable of field names to refresh.
        :param using_db: Specific DB connection to use instead of default bound.

        :raises OperationalError: If object has never been persisted.
        """
        if not self._saved_in_db:
            raise OperationalError("Can't refresh unpersisted record")
        fields = tuple(fields) if fields is not None else None
        db = using_db or self._choose_db()
        qs = QuerySet(self.__class__).using_db(db)
        if fields:
            qs = qs.only(*fields)
        obj = await qs.get(pk=self.pk)

        for field in fields or self._meta.fields_db_projection:
            setattr(self, field, getattr(obj, field, None))

    @classmethod
    def _choose_db(cls, for_write: bool = False) -> BaseDBAsyncClient:
        """
        Return the connection that will be used if this query is executed now.

        :param for_write: Whether this query for write.
        :return: BaseDBAsyncClient:
        """
        db = router.db_for_write(cls) if for_write else router.db_for_read(cls)
        return db or cls._meta.db

    @classmethod
    async def get_or_create(
        cls,
        defaults: dict | None = None,
        using_db: BaseDBAsyncClient | None = None,
        **kwargs: Any,
    ) -> tuple[Self, bool]:
        """
        Fetches the object if exists (filtering on the provided parameters),
        else creates an instance with any unspecified parameters as default values.

        :param defaults: Default values to be added to a created instance if it can't be fetched.
        :param using_db: Specific DB connection to use instead of default bound
        :param kwargs: Query parameters.
        :raises IntegrityError: If create failed
        :raises TransactionManagementError: If transaction error
        :raises ParamsError: If defaults conflict with kwargs, or if neither defaults nor kwargs is provided.
        """
        if not defaults:
            if not kwargs and defaults is None:
                raise ParamsError("You must provide filter kwargs or specify `defaults`")
            defaults = {}
        db = using_db or cls._choose_db(True)
        try:
            return await cls.filter(**kwargs).using_db(db).get(), False
        except DoesNotExist:
            return await cls._create_or_get(db, defaults, **kwargs)

    @classmethod
    async def _create_or_get(
        cls, db: BaseDBAsyncClient, defaults: dict, **kwargs
    ) -> tuple[Self, bool]:
        """Try to create, if fails with IntegrityError then try to get"""
        for key in defaults.keys() & kwargs.keys():
            if (default_value := defaults[key]) != (query_value := kwargs[key]):
                raise ParamsError(f"Conflict value with {key=}: {default_value=} vs {query_value=}")
        merged_defaults = {**kwargs, **defaults}
        try:
            async with in_transaction(connection_name=db.connection_name) as connection:
                return await cls.create(using_db=connection, **merged_defaults), True
        except IntegrityError:
            try:
                return await cls.filter(**kwargs).using_db(db).get(), False
            except DoesNotExist:
                pass
            raise

    @classmethod
    def _db_queryset(
        cls, using_db: BaseDBAsyncClient | None = None, for_write: bool = False
    ) -> QuerySet[Self]:
        db = using_db or cls._choose_db(for_write)
        return cls._meta.manager.get_queryset().using_db(db)

    @classmethod
    def select_for_update(
        cls,
        nowait: bool = False,
        skip_locked: bool = False,
        of: tuple[str, ...] = (),
        using_db: BaseDBAsyncClient | None = None,
        no_key: bool = False,
    ) -> QuerySet[Self]:
        """
        Make QuerySet select for update.

        Returns a queryset that will lock rows until the end of the transaction,
        generating a SELECT ... FOR UPDATE SQL statement on supported databases.
        """
        return cls._db_queryset(using_db, for_write=True).select_for_update(
            nowait, skip_locked, of, no_key=no_key
        )

    @classmethod
    async def update_or_create(
        cls: type[Self],
        defaults: dict | None = None,
        using_db: BaseDBAsyncClient | None = None,
        **kwargs: Any,
    ) -> tuple[Self, bool]:
        """
        A convenience method for updating an object with the given kwargs, creating a new one if necessary.

        Creation is attempted at most twice. Each concurrent insert conflict is followed by a
        fresh locked read, including after the last creation attempt.

        :param defaults: Default values used to update the object.
        :param using_db: Specific DB connection to use instead of default bound
        :param kwargs: Query parameters.
        :raises OperationalError: If repeated concurrent deletions exhaust conflict recovery.
        :raises ParamsError: If neither defaults nor kwargs is provided.
        """
        if not defaults:
            if not kwargs and defaults is None:
                raise ParamsError("You must provide filter kwargs or specify `defaults`")
            defaults = {}
        db = using_db or cls._choose_db(True)
        for attempt in range(3):
            async with in_transaction(connection_name=db.connection_name) as connection:
                instance = await cls.select_for_update().using_db(connection).get_or_none(**kwargs)
                if instance is not None:
                    await instance.update_from_dict(defaults).save(using_db=connection)
                    return instance, False
            if attempt == 2:
                break
            instance, created = await cls._create_or_get(db, defaults, **kwargs)
            if created:
                return instance, True
            # Retry the update path with a fresh instance after a concurrent insert.
        raise OperationalError(
            f"{cls.__name__}.update_or_create() could not recover from concurrent deletions"
        )

    @classmethod
    async def create(
        cls: type[Self], using_db: BaseDBAsyncClient | None = None, **kwargs: Any
    ) -> Self:
        """
        Create a record in the DB and returns the object.

        .. code-block:: python3

            user = await User.create(name="...", email="...")

        Equivalent to:

        .. code-block:: python3

            user = User(name="...", email="...")
            await user.save()

        :param using_db: Specific DB connection to use instead of default bound
        :param kwargs: Model parameters.
        """
        instance = cls(**kwargs)
        instance._saved_in_db = False
        db = using_db or cls._choose_db(True)
        await instance.save(using_db=db, force_create=True)
        return instance

    @classmethod
    def bulk_update(
        cls: type[Self],
        objects: Iterable[Self],
        fields: Iterable[str],
        batch_size: int | None = None,
        using_db: BaseDBAsyncClient | None = None,
    ) -> BulkUpdateQuery[Self]:
        """
        Update the given fields in each of the given objects in the database.
        This method efficiently updates the given fields on the provided model instances, generally with one query.

        .. code-block:: python3

            users = [
                await User.create(name="...", email="..."),
                await User.create(name="...", email="...")
            ]
            users[0].name = 'name1'
            users[1].name = 'name2'

            await User.bulk_update(users, fields=['name'])

        :param objects: List of objects to bulk create
        :param fields: The fields to update
        :param batch_size: How many objects are created in a single query
        :param using_db: Specific DB connection to use instead of default bound
        """
        return cls._db_queryset(using_db, for_write=True).bulk_update(objects, fields, batch_size)

    @classmethod
    async def in_bulk(
        cls: type[Self],
        id_list: Iterable[PRIMARY_KEY],
        field_name: str = "pk",
        using_db: BaseDBAsyncClient | None = None,
    ) -> dict[PRIMARY_KEY, Self]:
        """
        Return a dictionary mapping matching field values to their objects.
        Values with no match are omitted. An empty iterable returns an empty dictionary.

        :param id_list: An iterable of field values to look up
        :param field_name: Must be a unique field
        :param using_db: Specific DB connection to use instead of default bound
        """
        return await cls._db_queryset(using_db).in_bulk(id_list, field_name)

    @overload
    @classmethod
    def bulk_create(
        cls: type[Self],
        objects: Iterable[Self],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_fields: Iterable[str] | None = None,
        on_conflict: Iterable[str] | None = None,
        using_db: BaseDBAsyncClient | None = None,
        *,
        return_objects: Literal[False] = False,
    ) -> BulkCreateQuery[Self]: ...

    @overload
    @classmethod
    def bulk_create(
        cls: type[Self],
        objects: Iterable[Self],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_fields: Iterable[str] | None = None,
        on_conflict: Iterable[str] | None = None,
        using_db: BaseDBAsyncClient | None = None,
        *,
        return_objects: Literal[True],
    ) -> BulkCreateReturningQuery[Self]: ...

    @overload
    @classmethod
    def bulk_create(
        cls: type[Self],
        objects: Iterable[Self],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_fields: Iterable[str] | None = None,
        on_conflict: Iterable[str] | None = None,
        using_db: BaseDBAsyncClient | None = None,
        *,
        return_objects: bool,
    ) -> BulkCreateQuery[Self] | BulkCreateReturningQuery[Self]: ...

    @classmethod
    def bulk_create(
        cls: type[Self],
        objects: Iterable[Self],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_fields: Iterable[str] | None = None,
        on_conflict: Iterable[str] | None = None,
        using_db: BaseDBAsyncClient | None = None,
        *,
        return_objects: bool = False,
    ) -> BulkCreateQuery[Self] | BulkCreateReturningQuery[Self]:
        """
        Bulk insert operation:

        .. note::
            The bulk insert operation will do the minimum to ensure that the object
            created in the DB has all the defaults and generated fields set,
            but may be incomplete reference in Python.

            e.g. ``IntField`` primary keys will not be populated,
            unless ``return_objects=True`` is passed.

        This is recommended only for throw away inserts where you want to ensure optimal
        insert performance.

        .. code-block:: python3

            User.bulk_create([
                User(name="...", email="..."),
                User(name="...", email="...")
            ])

        **db_default behaviour:** Fields with ``db_default`` that are not explicitly
        set will use the database DEFAULT. However, within a single ``bulk_create``
        call, each ``db_default`` field must be treated consistently across *all*
        instances — either every instance provides an explicit value, or none of
        them do.  Mixing explicit values and database defaults for the same field
        raises :exc:`~tortoise.exceptions.OperationalError`.

        :param on_conflict: On conflict index name
        :param update_fields: Update fields when conflicts
        :param ignore_conflicts: Ignore conflicts when inserting
        :param objects: List of objects to bulk create
        :param batch_size: How many objects are created in a single query
        :param using_db: Specific DB connection to use instead of default bound
        :param return_objects: Return the list of saved objects, in the order they were passed,
            with their database-generated values (generated primary key, ``db_default`` fields)
            filled in. Only for databases that support ``INSERT ... RETURNING``
            (PostgreSQL and SQLite). By default nothing is returned and no values are read back.

            With ``ignore_conflicts``, objects skipped because of a conflict are not part of the
            returned list, and get no values from the database. With ``update_fields``, objects
            that updated an existing row are returned with the primary key of that row, and with
            its values for the ``db_default`` fields that were left unset. Other fields that are
            not in ``update_fields`` keep the value they have on the object. Both need a statement
            per object, so they are slower than a plain insert.

        :raises OperationalError: If a ``db_default`` field has mixed usage across
            instances (some provide a value, others rely on the database default).
        :raises UnSupportedError: If ``return_objects`` is used on a database without support
            for ``INSERT ... RETURNING``.
        """
        queryset: QuerySet[Self] = cls._db_queryset(using_db, for_write=True)
        if return_objects:
            return queryset.bulk_create(
                objects,
                batch_size,
                ignore_conflicts,
                update_fields,
                on_conflict,
                return_objects=True,
            )
        # Custom querysets may override bulk_create() without the return_objects parameter
        return queryset.bulk_create(
            objects, batch_size, ignore_conflicts, update_fields, on_conflict
        )

    @classmethod
    def first(cls, using_db: BaseDBAsyncClient | None = None) -> QuerySetSingle[Self | None]:
        """
        Generates a QuerySet that returns the first record.
        """
        return cls._db_queryset(using_db).first()

    @classmethod
    def last(cls, using_db: BaseDBAsyncClient | None = None) -> QuerySetSingle[Self | None]:
        """
        Generates a QuerySet that returns the last record.
        """
        return cls._db_queryset(using_db).last()

    @classmethod
    def filter(cls, *args: Q, **kwargs: Any) -> QuerySet[Self]:
        """
        Generates a QuerySet with the filter applied.

        :param args: Q functions containing constraints. Will be AND'ed.
        :param kwargs: Simple filter constraints.
        """
        return cls._meta.manager.get_queryset().filter(*args, **kwargs)

    @classmethod
    def latest(cls, *orderings: str) -> QuerySetSingle[Self | None]:
        """
        Generates a QuerySet with the filter applied that returns the last record.

        :params orderings: Fields to order by.
        """
        return cls._meta.manager.get_queryset().latest(*orderings)

    @classmethod
    def earliest(cls, *orderings: str) -> QuerySetSingle[Self | None]:
        """
        Generates a QuerySet with the filter applied that returns the first record.

        :params orderings: Fields to order by.
        """
        return cls._meta.manager.get_queryset().earliest(*orderings)

    @classmethod
    def exclude(cls, *args: Q, **kwargs: Any) -> QuerySet[Self]:
        """
        Generates a QuerySet with the exclude applied.

        :param args: Q functions containing constraints. Will be AND'ed.
        :param kwargs: Simple filter constraints.
        """
        return cls._meta.manager.get_queryset().exclude(*args, **kwargs)

    @classmethod
    def annotate(cls, **kwargs: Expression | Term) -> QuerySet[Self]:
        """
        Annotates the result set with extra Functions/Aggregations/Expressions.

        :param kwargs: Parameter name and the Function/Aggregation to annotate with.
        """
        return cls._meta.manager.get_queryset().annotate(**kwargs)

    @classmethod
    def all(cls, using_db: BaseDBAsyncClient | None = None) -> QuerySet[Self]:
        """
        Returns the complete QuerySet.
        """
        return cls._db_queryset(using_db)

    @classmethod
    def get(
        cls, *args: Q, using_db: BaseDBAsyncClient | None = None, **kwargs: Any
    ) -> QuerySetSingle[Self]:
        """
        Fetches a single record for a Model type using the provided filter parameters.

        .. code-block:: python3

            user = await User.get(username="foo")

        :param using_db: The DB connection to use
        :param args: Q functions containing constraints. Will be AND'ed.
        :param kwargs: Simple filter constraints.

        :raises MultipleObjectsReturned: If provided search returned more than one object.
        :raises DoesNotExist: If object can not be found.
        """
        return cls._db_queryset(using_db).get(*args, **kwargs)

    @classmethod
    def raw(cls, sql: str, using_db: BaseDBAsyncClient | None = None) -> RawSQLQuery:
        """
        Executes a RAW SQL and returns the result

        .. code-block:: python3

            result = await User.raw("select * from users where name like '%test%'")

        :param using_db: The specific DB connection to use
        :param sql: The raw sql.
        """
        return cls._db_queryset(using_db).raw(sql)

    @classmethod
    def exists(
        cls, *args: Q, using_db: BaseDBAsyncClient | None = None, **kwargs: Any
    ) -> ExistsQuery:
        """
        Return True/False whether record exists with the provided filter parameters.

        .. code-block:: python3

            result = await User.exists(username="foo")

        :param using_db: The specific DB connection to use.
        :param args: Q functions containing constraints. Will be AND'ed.
        :param kwargs: Simple filter constraints.
        """
        return cls._db_queryset(using_db).filter(*args, **kwargs).exists()

    @classmethod
    def get_or_none(
        cls, *args: Q, using_db: BaseDBAsyncClient | None = None, **kwargs: Any
    ) -> QuerySetSingle[Self | None]:
        """
        Fetches a single record for a Model type using the provided filter parameters or None.

        .. code-block:: python3

            user = await User.get_or_none(username="foo")

        :param using_db: The specific DB connection to use.
        :param args: Q functions containing constraints. Will be AND'ed.
        :param kwargs: Simple filter constraints.
        """
        return cls._db_queryset(using_db).get_or_none(*args, **kwargs)

    @classmethod
    async def fetch_for_list(
        cls,
        instance_list: Iterable[Model],
        *args: Any,
        using_db: BaseDBAsyncClient | None = None,
    ) -> None:
        """
        Fetches related models for provided list of Model objects.

        :param instance_list: List of Model objects to fetch relations for.
        :param args: Relation names to fetch.
        :param using_db: DO NOT USE
        """
        db = using_db or cls._choose_db()
        await db.executor_class(model=cls, db=db).fetch_for_list(instance_list, *args)

    @classmethod
    def _check(cls) -> None:
        """
        Calls various checks to validate the model.

        :raises ConfigurationError: If the model has not been configured correctly.
        """
        cls._check_together("unique_together")
        cls._check_together("indexes")

    @classmethod
    def _check_together(cls, together: str) -> None:
        """
        Check the value of "unique_together" option.

        :raises ConfigurationError: If the model has not been configured correctly.
        """
        _together = getattr(cls._meta, together)
        if not isinstance(_together, (tuple, list)):
            raise ConfigurationError(f"'{cls.__name__}.{together}' must be a list or tuple.")

        if any(not isinstance(unique_fields, (tuple, list, Index)) for unique_fields in _together):
            raise ConfigurationError(
                f"All '{cls.__name__}.{together}' elements must be lists or tuples."
            )

        for fields_tuple in _together:
            if isinstance(fields_tuple, Index):
                fields_tuple = fields_tuple.fields
            for field_name in fields_tuple:
                field = cls._meta.fields_map.get(field_name)

                if not field:
                    raise ConfigurationError(
                        f"'{cls.__name__}.{together}' has no '{field_name}' field."
                    )

                if isinstance(field, ManyToManyFieldInstance):
                    raise ConfigurationError(
                        f"'{cls.__name__}.{together}' '{field_name}' field refers"
                        " to ManyToMany field."
                    )

    @classmethod
    def _describe_index(
        cls, index: Index | tuple[str, ...], serializable: bool
    ) -> Index | tuple[str, ...] | dict:
        if isinstance(index, Index):
            return index.describe() if serializable else index

        return index

    @classmethod
    def describe(cls, serializable: bool = True) -> dict:
        """
        Describes the given list of models or ALL registered models.

        :param serializable:
            ``False`` if you want raw python objects,
            ``True`` for JSON-serializable data. (Defaults to ``True``)

        :return:
            A dictionary containing the model description.

            The base dict has a fixed set of keys that reference a list of fields
            (or a single field in the case of the primary key):

            .. code-block:: python3

                {
                    "name":                 str     # Qualified model name
                    "app":                  str     # 'App' namespace
                    "table":                str     # DB table name
                    "abstract":             bool    # Is the model Abstract?
                    "description":          str     # Description of table (nullable)
                    "docstring":            str     # Model docstring (nullable)
                    "unique_together":      [...]   # List of List containing field names that
                                                    #  are unique together
                    "pk_field":             {...}   # Primary key field
                    "data_fields":          [...]   # Data fields
                    "fk_fields":            [...]   # Foreign Key fields FROM this model
                    "backward_fk_fields":   [...]   # Foreign Key fields TO this model
                    "o2o_fields":           [...]   # OneToOne fields FROM this model
                    "backward_o2o_fields":  [...]   # OneToOne fields TO this model
                    "m2m_fields":           [...]   # Many-to-Many fields
                }

            Each field is specified as defined in :meth:`tortoise.fields.base.Field.describe`
        """
        return {
            "name": cls._meta.full_name,
            "app": cls._meta.app,
            "table": cls._meta.db_table,
            "abstract": cls._meta.abstract,
            "description": cls._meta.table_description or None,
            "docstring": inspect.cleandoc(cls.__doc__ or "") or None,
            "unique_together": cls._meta.unique_together or [],
            "indexes": [cls._describe_index(index, serializable) for index in cls._meta.indexes],
            "pk_field": cls._meta.fields_map[cls._meta.pk_attr].describe(serializable),
            "data_fields": [
                field.describe(serializable)
                for name, field in cls._meta.fields_map.items()
                if name != cls._meta.pk_attr and name in (cls._meta.fields - cls._meta.fetch_fields)
            ],
            "fk_fields": [
                field.describe(serializable)
                for name, field in cls._meta.fields_map.items()
                if name in cls._meta.fk_fields
            ],
            "backward_fk_fields": [
                field.describe(serializable)
                for name, field in cls._meta.fields_map.items()
                if name in cls._meta.backward_fk_fields
            ],
            "o2o_fields": [
                field.describe(serializable)
                for name, field in cls._meta.fields_map.items()
                if name in cls._meta.o2o_fields
            ],
            "backward_o2o_fields": [
                field.describe(serializable)
                for name, field in cls._meta.fields_map.items()
                if name in cls._meta.backward_o2o_fields
            ],
            "m2m_fields": [
                field.describe(serializable)
                for name, field in cls._meta.fields_map.items()
                if name in cls._meta.m2m_fields
            ],
        }

    def __await__(self) -> Generator[Any, None, Self]:
        async def _self() -> Self:
            return self

        return _self().__await__()

    class Meta:
        """
        The ``Meta`` class is used to configure metadata for the Model.

        Usage:

        .. code-block:: python3

            class Foo(Model):
                ...

                class Meta:
                    table="custom_table"
                    unique_together=(("field_a", "field_b"), )
        """
