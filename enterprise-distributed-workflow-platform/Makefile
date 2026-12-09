.PHONY: up down logs ps test test-docker scale-worker clean

up:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f --tail=150

ps:
	docker compose ps

test:
	python -m pytest

test-docker:
	docker compose run --rm api pytest

scale-worker:
	docker compose up --build -d --scale worker=3

clean:
	docker compose down -v
