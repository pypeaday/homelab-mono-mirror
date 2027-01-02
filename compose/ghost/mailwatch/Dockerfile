FROM python:3.12-slim
WORKDIR /app
COPY app/ /app/
RUN python3 /app/mailwatch_core.py --self-test && python3 /app/dh_reply_consumer.py --self-test
CMD ["python3", "/app/mailwatch_core.py"]
