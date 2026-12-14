# Kiro prompts: serverless café (agent build)

Run these in order, in a Kiro CLI session opened in the project folder
(`~/Desktop/Cloud Computing/cafe-serverless`). Every resource carries the `-agent`
suffix and the tag `Project=cafe-serverless-agent`, so it never touches the
hand-built resources. Region: us-east-1.

## Prompt 1 - Check the environment and build the package
```
You are helping me deploy a serverless café app on AWS in us-east-1. Work in the current folder.
1. Run `aws sts get-caller-identity` and `aws --version` and show me the output (mask the account ID when you summarise it).
2. Run `python3 -I -m unittest discover -s tests -v` and report the result.
3. Run `scripts/build.sh "$HOME/Desktop/Cloud Computing/cafe-app"` to build build/cafe-lambda.zip, and show the last lines of the output.
Do not create any AWS resource yet.
```

## Prompt 2 - DynamoDB tables and seed data
```
Create two DynamoDB tables in us-east-1, both on-demand (PAY_PER_REQUEST), Standard class, with the tag Project=cafe-serverless-agent:
- cafe-product-agent, partition key `id` (Number)
- cafe-order-agent, partition key `order_number` (Number)
Wait until both are ACTIVE. Then create seed/products-agent.json from seed/products.json by replacing the table name "cafe-product" with "cafe-product-agent" (do not edit the original), load it with `aws dynamodb batch-write-item --request-items file://seed/products-agent.json`, confirm UnprocessedItems is empty, and run a scan with --select COUNT. Expect 9 items. Show me each command and its output.
```

## Prompt 3 - IAM role and policy (least privilege)
```
Create IAM resources for the Lambda function, all tagged Project=cafe-serverless-agent:
1. Policy `cafe-serverless-agent-dynamodb-policy`: copy iam/lambda-dynamodb-policy.json to iam/lambda-dynamodb-policy-agent.json, replace <ACCOUNT_ID> with my real account ID (from sts get-caller-identity) and the table names with cafe-product-agent and cafe-order-agent, then create the policy from that file. Do not commit the file with a real account ID; add it to .gitignore.
2. Role `cafe-serverless-agent-lambda-role` using iam/lambda-trust-policy.json.
3. Attach the AWS managed policy AWSLambdaBasicExecutionRole and the new policy to the role.
Show the commands and outputs. Do not grant any other permission.
```

## Prompt 4 - Lambda function and HTTP API
```
Wait about 10 seconds for the IAM role to propagate, then:
1. Create Lambda function `cafe-serverless-agent-function`: python3.13 runtime, x86_64, handler lambda_function.lambda_handler, memory 256 MB, timeout 15 s, role cafe-serverless-agent-lambda-role, code from build/cafe-lambda.zip, tag Project=cafe-serverless-agent. Environment variables: PRODUCT_TABLE=cafe-product-agent, ORDER_TABLE=cafe-order-agent, CURRENCY=$, TIME_ZONE=America/New_York, SHOW_SERVER_INFO=true.
2. Create an HTTP API `cafe-serverless-agent-api` (apigatewayv2) with a Lambda proxy integration, payload format 2.0, routes `ANY /` and `ANY /{proxy+}`, an auto-deploy `$default` stage, tag Project=cafe-serverless-agent.
3. Add the lambda:InvokeFunction permission so API Gateway can call the function (scope SourceArn to this API).
4. Print the invoke URL.
Show every command and output.
```

## Prompt 5 - Verify
```
Verify the deployment and show real outputs only:
1. curl the invoke URL + /cafe/api/menu and confirm 9 items.
2. curl -i the invoke URL + /cafe/ and confirm HTTP 200 with HTML containing "Server Information"; curl -I a css and an image file under /cafe/.
3. Place an order: `curl -s -X POST --data-urlencode "productId[]=1" --data-urlencode "quantity[]=2" --data-urlencode "productId[]=2" --data-urlencode "quantity[]=1" <invoke URL>/cafe/processOrder` (2 croissants and 1 donut). Expect total $4.00 and order number 1.
4. curl /cafe/api/orders and `aws dynamodb scan --table-name cafe-order-agent --no-cli-pager`.
5. `aws lambda get-function-configuration` and `aws apigatewayv2 get-apis` for the -agent resources, and list resources by tag Project=cafe-serverless-agent.
Summarise pass/fail per check in a table.
```

## Prompt 6 - CLEANUP (run only after the report is submitted)
```
Delete everything tagged Project=cafe-serverless-agent in us-east-1, in this order, showing each command and confirming each deletion: the HTTP API cafe-serverless-agent-api; the Lambda function cafe-serverless-agent-function; the CloudWatch log group /aws/lambda/cafe-serverless-agent-function; detach policies from and delete the role cafe-serverless-agent-lambda-role; delete the policy cafe-serverless-agent-dynamodb-policy; delete the DynamoDB tables cafe-product-agent and cafe-order-agent. Do not touch anything without the -agent suffix. Finish by listing resources by that tag to prove nothing is left.
```
