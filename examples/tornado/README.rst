Tortoise-ORM Tornado example
============================

Tornado does not need a Tortoise-ORM contrib helper. Initialise
Tortoise-ORM before starting the Tornado application, use the ORM as
normal inside request handlers, and close the connections when the
application shuts down.

Usage
-----

.. code-block:: sh

    python3 main.py
