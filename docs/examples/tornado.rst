.. _example_tornado:

===============
Tornado Example
===============

This example shows how to use Tortoise-ORM with Tornado. Initialise
Tortoise-ORM before starting the application, use the ORM as normal
inside request handlers, and close the connections when the
application shuts down.

**Usage:**

.. code-block:: sh

    python3 main.py

models.py
=========

.. literalinclude::  ../../examples/tornado/models.py

main.py
=======

.. literalinclude::  ../../examples/tornado/main.py
