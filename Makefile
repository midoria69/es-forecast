.PHONY: install demo serve live test

install:
	pip install -r requirements-dev.txt

demo:
	python -m esf demo

serve:
	python -m http.server -d site 8000

live:
	python -m esf run --source live

test:
	python -m pytest
