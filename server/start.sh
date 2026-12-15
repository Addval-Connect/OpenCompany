#!/bin/bash
# Start the Python server

python -m uvicorn main:app --host 0.0.0.0 --port ${PORT:?not set - defaults live in .env.template} --log-level warning
