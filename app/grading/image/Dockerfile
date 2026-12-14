FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
# The runner keeps -B and a read-only filesystem. Cache the standard library at build time.
COPY --chmod=0644 sitecustomize.py /usr/local/lib/python3.13/sitecustomize.py
RUN python -I -m compileall -q -j 1 --invalidation-mode timestamp -x '/site-packages/' /usr/local/lib/python3.13
