.. _databases:

=========
Databases
=========

Tortoise currently supports the following databases:

* SQLite (using ``aiosqlite``）
* PostgreSQL >= 9.4 (using ``asyncpg`` or ``psycopg``)
* MySQL/MariaDB (using ``asyncmy`` or ``aiomysql``)
* Microsoft SQL Server (using ``asyncodbc``)

To use, please ensure that corresponding asyncio driver is installed.

.. _db_url:

DB_URL
======

Tortoise supports specifying Database configuration in a URL form. The form is:

:samp:`{DB_TYPE}://{USERNAME}:{PASSWORD}@{HOST}:{PORT}/{DB_NAME}?{PARAM1}=value&{PARAM2}=value`

If password contains special characters it need to be URL encoded:

.. code-block::  python3

    >>> import urllib.parse
    >>> urllib.parse.quote_plus("kx%jj5/g")
    'kx%25jj5%2Fg'

.. note::

    Passwords containing ``%`` followed by valid hex digits (e.g., ``foo%bar``)
    may not be parsed correctly from a URL string, because the URL parser interprets
    such sequences as percent-encoded characters. If your password contains ``%``,
    either percent-encode it (as shown above) or use the dict-based configuration
    format instead, which bypasses URL parsing entirely:

    .. code-block:: python3

        await Tortoise.init(config={
            "connections": {
                "default": {
                    "engine": "tortoise.backends.asyncpg",
                    "credentials": {
                        "host": "127.0.0.1",
                        "port": 5432,
                        "user": "myuser",
                        "password": "ADM[r$VIS]",
                        "database": "mydb",
                    }
                }
            },
            "apps": {
                "models": {
                    "models": ["myapp.models"],
                    "default_connection": "default",
                }
            },
        })

The supported ``DB_TYPE``:

``sqlite``:
    Typically in the form of :samp:`sqlite://{DB_FILE}`
    So if the ``DB_FILE`` is "/data/db.sqlite3" then the string will be ``sqlite:///data/db.sqlite`` (note the three /'s)
``postgres``
    Using ``asyncpg``:
    Typically in the form of :samp:`postgres://postgres:pass@db.host:5432/somedb`

    Or specifically ``asyncpg``/``psycopg`` using:

    - ``psycopg``: :samp:`psycopg://postgres:pass@db.host:5432/somedb`
    - ``asyncpg``: :samp:`asyncpg://postgres:pass@db.host:5432/somedb`
``mysql``:
    Typically in the form of :samp:`mysql://myuser:mypass@db.host:3306/somedb`
``mssql``:
    Typically in the form of :samp:`mssql://myuser:mypass@db.host:1433/somedb?driver=the odbc driver`
    You can also pass driver options such as :samp:`encrypt` and
    :samp:`trust_server_certificate` (or their ODBC-cased equivalents
    :samp:`Encrypt` and :samp:`TrustServerCertificate`) which will be appended
    to the DSN. For example::

        mssql://myuser:mypass@db.host:1433/somedb?driver=ODBC%20Driver%2018%20for%20SQL%20Server&encrypt=no&trust_server_certificate=yes

Capabilities
============

Since each database has a different set of features we have a ``Capabilities`` that is registered on each client.
Primarily this is to work around larger-than SQL differences, or common issues.

.. autoclass:: tortoise.backends.base.client.Capabilities
    :members:


SQLite
======

SQLite is an embedded database, and can run on a file or in-memory. Good database for local development or testing of code logic, but not recommended for production use.

.. caution::

    SQLite doesn't support many of the common datatypes natively, although we do emulation where we can, not everything is perfect.

    For example ``DecimalField`` has precision preserved by storing values as strings, except when doing aggregates/ordering/filtering on it. In those cases we have to cast to/from floating-point numbers.

    Similarly case-insensitivity is only partially implemented.

DB URL is typically in the form of :samp:`sqlite://{DB_FILE}`
So if the ``DB_FILE`` is "/data/db.sqlite3" then the string will be ``sqlite:///data/db.sqlite`` (note the three /'s)

Required Parameters
-------------------

``file_path``:
    Path to SQLite3 file. ``:memory:`` is a special path that indicates in-memory database.

Optional parameters:
--------------------

SQLite optional parameters is basically any of the ``PRAGMA`` statements documented `here. <https://sqlite.org/pragma.html#toc>`__

``journal_mode`` (defaults to ``WAL``):
    Specify SQLite journal mode.
``journal_size_limit`` (defaults to ``16384``):
    The journal size.
``foreign_keys``  (defaults to ``ON``)
    Set to ``OFF`` to not enforce referential integrity.


PostgreSQL
==========

DB URL is typically in the form of :samp:`postgres://postgres:pass@db.host:5432/somedb`, or, if connecting via Unix domain socket :samp:`postgres:///somedb`.

To fail over between several servers, list the hosts separated by commas, each with an optional port: :samp:`postgres://postgres:pass@host1:5432,host2:5433/somedb?target_session_attrs=read-write`. This works with both ``asyncpg`` and ``psycopg``.

Required Parameters
-------------------

``user``:
    Username to connect with.
``password``:
    Password for username.
``host``:
    Network host that database is available at.
``port``:
    Network port that database is available at. (defaults to ``5432``)
``database``:
    Database to use.

Optional parameters:
--------------------

PostgreSQL optional parameters are pass-though parameters to the driver, see `here <https://magicstack.github.io/asyncpg/current/api/index.html#connection-pools>`__ for more details.

``minsize`` (defaults to ``1``):
    Minimum connection pool size
``maxsize`` (defaults to ``5``):
    Maximum connection pool size
``max_queries`` (defaults to ``50000``):
    Maximum no of queries before a connection is closed and replaced.
``max_inactive_connection_lifetime`` (defaults to ``300.0``):
    Duration of inactive connection before assuming that it has gone stale, and force a re-connect.
``schema`` (uses user's default schema by default):
    A specific schema to use by default.
``ssl`` (defaults to ''False``):
    Either ``True`` or a custom SSL context for self-signed certificates. See :ref:`db_ssl` for more info.
``sslmode`` (defaults to the driver's own default):
    One of the libpq modes ``disable``, ``allow``, ``prefer``, ``require``, ``verify-ca`` or ``verify-full``, e.g. ``?sslmode=disable`` in the DB URL. Use either ``ssl`` or ``sslmode``: setting both raises ``ConfigurationError``.

In case any of ``user``, ``password``, ``host``, ``port`` parameters is missing, we are letting ``asyncpg``/``psycopg`` retrieve it from default sources (standard PostgreSQL environment variables or default values).

.. _db_password_callable:

Rotating credentials
--------------------

``password`` also accepts a callable, which is invoked every time a new connection is
opened. The callable may be synchronous or asynchronous, and must return a string.

This makes Tortoise usable with short-lived credentials such as AWS RDS/Aurora IAM
authentication tokens, Azure Entra ID tokens or Vault leases, where the password expires
long before the pool does:

.. code-block:: python3

    async def get_token() -> str:
        return await mint_short_lived_token()

    await Tortoise.init(
        config={
            "connections": {
                "default": {
                    "engine": "tortoise.backends.asyncpg",
                    "credentials": {
                        "host": "db.host",
                        "port": 5432,
                        "user": "someuser",
                        "password": get_token,
                        "database": "somedb",
                    },
                }
            },
            "apps": {...},
        }
    )

The callable is responsible for caching: it is awaited for every new connection the pool
creates, so an expensive token request should be memoized until shortly before expiry.

.. note::
   Callable passwords cannot be expressed in a DB URL, so this requires dictionary
   configuration. They are supported on the ``asyncpg`` and ``psycopg`` backends only.


MySQL/MariaDB
=============

DB URL is typically in the form of :samp:`mysql://myuser:mypass@db.host:3306/somedb`

Bulk upserts use ``VALUES(column)`` assignments for compatibility with MariaDB
and older MySQL versions. MySQL 8.0.20 and later deprecate this form and may emit
a deprecation warning, but still accept it. When using ``asyncmy``, statements
that produce server warnings also require an extra round trip to fetch and log
those warnings.

Required Parameters
-------------------

``user``:
    Username to connect with.
``password``:
    Password for username.
``host``:
    Network host that database is available at.
``port``:
    Network port that database is available at. (defaults to ``3306``)
``database``:
    Database to use.

Optional parameters:
--------------------

MySQL optional parameters are pass-though parameters to the driver, see `here <https://aiomysql.readthedocs.io/en/latest/connection.html#connection>`__ for more details.

``minsize`` (defaults to ``1``):
    Minimum connection pool size
``maxsize`` (defaults to ``5``):
    Maximum connection pool size
``connect_timeout`` (defaults to ``None``):
    Duration to wait for connection before throwing error.
``echo`` (defaults to ``False``):
    Set to `True`` to echo SQL queries (debug only)
``charset`` (defaults to ``utf8mb4``):
    Sets the character set in use
``ssl`` (defaults to ``False``):
    Either ``True`` or a custom SSL context for self-signed certificates. See :ref:`db_ssl` for more info.

.. _db_ssl:

MSSQL/Oracle
============

DB URL is typically in the form of :samp:`mssql or oracle://myuser:mypass@db.host:1433/somedb?driver={the odbc driver}`

Required Parameters
-------------------

``user``:
    Username to connect with.
``password``:
    Password for username.
``host``:
    Network host that database is available at.
``port``:
    Network port that database is available at. (defaults to ``1433``)
``database``:
    Database to use.
``driver``:
    The ODBC driver to use. Actual name of the ODBC driver in your `odbcinst.ini` file (you can find it's location using `odbcinst -j` command). It requires `unixodbc` to be installed in your system.

Optional parameters:
--------------------

MSSQL/Oracle optional parameters are pass-though parameters to the driver, see `here <https://github.com/tortoise/asyncodbc>`__ for more details.

``minsize`` (defaults to ``1``):
    Minimum connection pool size
``maxsize`` (defaults to ``10``):
    Maximum connection pool size
``pool_recycle`` (defaults to ``-1``):
    Pool recycle timeout in seconds.
``echo`` (defaults to ``False``):
    Set to ``True`` to echo SQL queries (debug only)

Encoding in Oracle:
============

If you get ``???`` values in Varchar fields instead of your actual text (russian/chinese/etc), then set ``NLS_LANG`` variable in your client environment to support UTF8. For example, `"American_America.UTF8"`.


Passing in custom SSL Certificates
==================================

To pass in a custom SSL Cert, one has to use the verbose init structure as the URL parser can't
handle complex objects.

.. code-block::  python3

    # Here we create a custom SSL context
    import ssl
    ctx = ssl.create_default_context()
    # And in this example we disable validation...
    # Please don't do this. Look at the official Python ``ssl`` module documentation
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    # Here we do a verbose init
    await Tortoise.init(
        config={
            "connections": {
                "default": {
                    "engine": "tortoise.backends.asyncpg",
                    "credentials": {
                        "database": None,
                        "host": "127.0.0.1",
                        "password": "moo",
                        "port": 54321,
                        "user": "postgres",
                        "ssl": ctx  # Here we pass in the SSL context
                    }
                }
            },
            "apps": {
                "models": {
                    "models": ["some.models"],
                    "default_connection": "default",
                }
            },
        }
    )

.. _base_db_client:

Base DB client
==============

The Base DB client interface is provided here, but should only be directly used as an advanced case.

.. automodule:: tortoise.backends.base.client

    .. autoclass:: BaseDBAsyncClient
        :members:
        :exclude-members: query_class, executor_class, schema_generator, capabilities
