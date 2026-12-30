.DEFAULT_GOAL := help
.PHONY: help up start stop restart rebuild logs status open

help: ## Show these commands
	@awk -F ':.*## ' '/^[a-z]+:.*## /{printf "  make %-9s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

up: ## Start the app, including any code changes
	docker compose up -d --build

start: ## Start the app
	docker compose up -d

stop: ## Stop the app (records are kept)
	docker compose down

restart: ## Restart the app
	docker compose restart

rebuild: ## Rebuild and start after changing the code
	docker compose up -d --build

logs: ## Follow the logs (Ctrl+C to exit)
	docker compose logs -f

status: ## Show whether the app is running
	docker compose ps

open: ## Open the app in the browser
	open http://127.0.0.1:8791/
