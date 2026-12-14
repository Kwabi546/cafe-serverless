# Serverless café (API Gateway + Lambda + DynamoDB)

SEIS 615 assignment: the café app converted to a serverless implementation.

```
Browser -> Amazon API Gateway (HTTP API) -> AWS Lambda (Python) -> Amazon DynamoDB
```

One Lambda function serves the HTML pages, the CSS/images (packaged in the zip) and a JSON API.

| Path | Purpose |
| --- | --- |
| `lambda_function.py` | The handler (routes, DynamoDB access, pages, JSON API) |
| `seed/products.json` | Menu items for table `cafe-product` (`aws dynamodb batch-write-item`) |
| `iam/` | Least-privilege policy template (`<ACCOUNT_ID>` placeholder) and Lambda trust policy |
| `scripts/build.sh` | Builds `build/cafe-lambda.zip` |
| `tests/test_lambda_local.py` | 17 unit tests with a fake DynamoDB table |
| `kiro-prompts-serverless.md` | Prompts used for the AI-agent build, plus the cleanup prompt |

## Build and test

```bash
python3 -I -m unittest discover -s tests -v
scripts/build.sh "<path to the unzipped class cafe-app folder>"   # needs cafe/css and cafe/images
```

The class CSS and images are course material and are not in this repository.

## Deploy (summary)

1. DynamoDB: `cafe-product` (partition key `id`, Number) and `cafe-order` (`order_number`, Number), on-demand.
2. Load the menu: `aws dynamodb batch-write-item --request-items file://seed/products.json`.
3. IAM: policy from `iam/lambda-dynamodb-policy.json` (replace `<ACCOUNT_ID>`) + role trusting `lambda.amazonaws.com` with `AWSLambdaBasicExecutionRole`.
4. Lambda: Python, handler `lambda_function.lambda_handler`, 256 MB, 15 s, upload `build/cafe-lambda.zip`.
   Environment: `PRODUCT_TABLE`, `ORDER_TABLE`, `CURRENCY`, `TIME_ZONE`, `SHOW_SERVER_INFO`.
5. API Gateway HTTP API: Lambda proxy integration (payload 2.0), routes `ANY /` and `ANY /{proxy+}`, `$default` stage with auto-deploy.
6. Open `<invoke URL>/cafe/`.

## Cleanup

Delete the API, function, log group, role, policy and both tables (see `kiro-prompts-serverless.md`, Prompt 6).
