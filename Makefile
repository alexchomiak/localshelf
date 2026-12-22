.PHONY: test image-test test-built-image
test:
	python3 -m unittest discover -s tests -v
	cd kindle/localshelf.koplugin && for f in *.lua; do luac -p "$$f" || exit 1; done && for t in ../../tests/*test.lua; do lua "$$t" || exit 1; done
image-test:
	docker build -t localshelf:local-test .
	$(MAKE) test-built-image

test-built-image:
	docker run --rm --network none --entrypoint calibredb localshelf:local-test --version
	docker run --rm --network none --tmpfs /tmp:rw,size=512m -e RUN_CALIBRE_TEST=1 -e HOME=/tmp -i --entrypoint python3 localshelf:local-test - -v < tests/test_bridge.py
