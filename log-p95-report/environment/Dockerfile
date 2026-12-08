FROM python:3.12-slim

WORKDIR /app
COPY generate_data.py /tmp/generate_data.py
# Data is generated at build time with a fixed seed, then the generator is deleted
# so the agent cannot read the ground-truth logic.
RUN python /tmp/generate_data.py /app/logs && rm /tmp/generate_data.py

CMD ["/bin/bash"]
