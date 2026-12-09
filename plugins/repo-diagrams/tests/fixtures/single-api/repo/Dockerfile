FROM python:3.12-slim
WORKDIR /service
COPY api.py schema.sql ./
ENV BILLING_DB=/data/billing.sqlite
VOLUME ["/data"]
EXPOSE 8080
CMD ["python", "api.py"]
