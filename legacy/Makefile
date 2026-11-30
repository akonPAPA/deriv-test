PYTHON ?= python3
COMPOSE := docker compose -f deploy/docker-compose.yml

.PHONY: run validate test docs-check up down logs demo token clean

run:
	$(PYTHON) main.py

validate:
	$(PYTHON) validate.py

test:
	$(PYTHON) -m unittest discover -s tests -v

docs-check:
	$(PYTHON) scripts/check_docs.py

up:
	$(COMPOSE) up --build

down:
	$(COMPOSE) down -v

logs:
	$(COMPOSE) logs -f

demo:
	$(PYTHON) scripts/demo_client.py

token:
	$(PYTHON) scripts/get_token.py

clean:
	rm -rf __pycache__ support_ai/__pycache__ keycloak_auth/__pycache__ service/__pycache__ tests/__pycache__ scripts/__pycache__
