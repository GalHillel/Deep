# A computer of a Deep user: Python, an ssh program and the wheel. No Git.
FROM python:3.13-slim
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends openssh-client strace >/dev/null
COPY dist/*.whl /tmp/
RUN pip install -q --no-cache-dir /tmp/*.whl
COPY scenario.py report.py monitor/sitecustomize.py /check/
ENV PYTHONPATH=/check/monitor_path
RUN mkdir /check/monitor_path && mv /check/sitecustomize.py /check/monitor_path/
WORKDIR /work
