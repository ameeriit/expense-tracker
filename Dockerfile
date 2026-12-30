FROM python:3.13-alpine
WORKDIR /app
COPY app.py index.html ./
ENV PYTHONUNBUFFERED=1 EXPENSES_HOST=0.0.0.0 EXPENSES_DATA=/data
CMD ["python", "app.py", "--no-browser"]
