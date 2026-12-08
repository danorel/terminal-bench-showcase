FROM python:3.12-slim

# tzdata gives zoneinfo its database on slim images; pytest is baked in so grading needs no network.
RUN pip install --no-cache-dir tzdata==2025.2 pytest==8.4.1

WORKDIR /app
COPY generate_data.py /tmp/build/generate_data.py
COPY ops/ /tmp/build/ops/
# Logs and ops files are generated at build time with a fixed seed; the generator (which also
# holds the ground-truth logic) is deleted afterwards so the agent cannot read it.
RUN python /tmp/build/generate_data.py /app && rm -rf /tmp/build

CMD ["/bin/bash"]
