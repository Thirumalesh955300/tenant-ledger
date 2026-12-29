Install (Python 3.11+): `pip install -r requirements.txt`
Create a key (roles: read, write, support): `python -m app.admin "Northbridge Advisory" alice write`
Run: `uvicorn app.main:app`, then open http://127.0.0.1:8000/docs and authorise with the key.
Test: `python -m pytest`
