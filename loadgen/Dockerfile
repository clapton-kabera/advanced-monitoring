FROM python:3.12-slim
RUN pip install --no-cache-dir requests==2.32.3
COPY loadgen.py /loadgen.py
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "/loadgen.py"]
