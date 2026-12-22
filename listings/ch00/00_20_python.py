from urllib.parse import urlsplit, parse_qs

url = "https://billing.example.com:8443/v1/invoices/INV-1042?include=charges"
parts = urlsplit(url)
print(parts.scheme, parts.hostname, parts.port)
print(parts.path)
print(parse_qs(parts.query))
