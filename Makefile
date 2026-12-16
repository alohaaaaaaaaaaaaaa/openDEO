PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
ROOT ?= out/studio
PORT ?= 8765

.PHONY: help frontend studio clean

help:
	@printf '%s\n' \
	  'make frontend   安装前端依赖并构建工作台' \
	  'make studio     启动工作台，可用 ROOT 和 PORT 指定项目库和端口' \
	  'make clean      清理 Python 缓存和编译后的工作台'

frontend:
	cd frontend && npm ci && npm run build

studio: packages/va/studio/index.html
	"$(PYTHON)" -m va.cli studio --root "$(ROOT)" --port "$(PORT)"

packages/va/studio/index.html:
	$(MAKE) frontend

clean:
	find packages desktop -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf packages/va/studio/assets packages/va/studio/index.html
