.PHONY: test-backend test-frontend lint build-apk smoke

PYTHON ?= .venv/Scripts/python.exe
PYTEST ?= .venv/Scripts/pytest.exe

test-backend:
	$(PYTEST) backend/tests -v

test-frontend:
	npm --prefix frontend run test
	npm --prefix frontend run build

lint:
	$(PYTHON) -m ruff check backend
	npm --prefix frontend run lint

build-apk:
	npm --prefix frontend run build
	npx --prefix frontend cap sync android
	cd frontend/android && ./gradlew assembleDebug

smoke:
	$(PYTEST) backend/tests/test_smoke.py -v
	npm --prefix frontend run build
