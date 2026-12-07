# TalentScan AI — AWS CloudFormation Deployment

## Stack Overview

| Stack file | Stack name | What it creates |
|---|---|---|
| `01-network.yml` | `talentscan-network` | VPC, subnets, security groups, ALB, ACM cert |
| `02-storage.yml` | `talentscan-storage` | ECR repos, S3 bucket, ElastiCache Redis, Secrets Manager, IAM roles |
| `03-ecs.yml` | `talentscan-ecs` | ECS cluster + 5 task definitions + 5 services |
| `04-cdn.yml` | `talentscan-cdn` | CloudFront distribution (deploy in us-east-1) |

Stacks import each other's outputs using `!ImportValue`. Deploy in order.

---

## First-time deploy

### 1. Install prerequisites

```bash
# AWS CLI v2
curl "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o "awscliv2.zip"
unzip awscliv2.zip && sudo ./aws/install

# Configure credentials
aws configure
# AWS Access Key ID: ...
# AWS Secret Access Key: ...
# Default region: ap-south-1
# Default output format: json
```

### 2. Set environment variables

Copy `.env.example` from the project root, fill in real values, then export them:

```bash
export PROJECT_NAME=talentscan
export ENVIRONMENT=production
export AWS_REGION=ap-south-1
export DOMAIN_NAME=yourdomain.com

# Secrets (never commit these)
export GOOGLE_API_KEY=your_key
export SUPABASE_URL=https://xxxx.supabase.co
export SUPABASE_ANON_KEY=eyJ...
export SUPABASE_SERVICE_ROLE_KEY=eyJ...
export SUPABASE_JWT_SECRET=your_jwt_secret
export DATABASE_URL=postgresql+asyncpg://postgres:pw@db.xxxx.supabase.co:5432/postgres
export ALLOWED_ORIGINS=https://yourdomain.com
export GITHUB_PAT=ghp_...          # optional
export JSEARCH_API_KEY=...         # optional
export LIVEKIT_URL=wss://...       # optional
export LIVEKIT_API_KEY=...         # optional
export LIVEKIT_API_SECRET=...      # optional
```

### 3. Run bootstrap

From the repo root:

```bash
chmod +x infrastructure/deploy.sh
./infrastructure/deploy.sh bootstrap
```

This deploys stacks 1–3 in order and prints the ALB DNS name.

### 4. Configure DNS

After bootstrap, add two records in your DNS provider (Route 53 or any registrar):

| Record type | Name | Value |
|---|---|---|
| `CNAME` | `api.yourdomain.com` | ALB DNS printed by bootstrap |
| (later) `CNAME` or `A` alias | `yourdomain.com` | CloudFront domain from stack 04 |

Also add the ACM validation CNAME that the AWS Console shows for your certificate.
Wait until the cert status changes to **Issued** before continuing.

### 5. Deploy stack 04 (CloudFront)

CloudFront requires an ACM certificate **in us-east-1**, regardless of your app region.

```bash
# If your AWS_REGION is already us-east-1, reuse the cert from stack 01:
CF_CERT_ARN=$(aws cloudformation describe-stacks \
  --stack-name talentscan-network \
  --query "Stacks[0].Outputs[?OutputKey=='TLSCertificateArn'].OutputValue" \
  --output text --region us-east-1)

# If your app region is NOT us-east-1, create a separate cert first:
aws acm request-certificate \
  --domain-name yourdomain.com \
  --subject-alternative-names "*.yourdomain.com" \
  --validation-method DNS \
  --region us-east-1
# Add the validation CNAME, wait for Issued status, then get the ARN.

export CF_CERT_ARN=arn:aws:acm:us-east-1:...
./infrastructure/deploy.sh stack 04-cdn
```

### 6. Run database migrations

Run once against your Supabase project:

```bash
SUPABASE_DB_URL="postgresql://postgres:your_password@db.xxxx.supabase.co:5432/postgres"

psql "$SUPABASE_DB_URL" -f backend/migrations/001_initial_schema.sql
psql "$SUPABASE_DB_URL" -f backend/migrations/002_rls_policies.sql
psql "$SUPABASE_DB_URL" -f backend/migrations/003_job_feed.sql
psql "$SUPABASE_DB_URL" -f backend/migrations/004_interview_tables.sql
```

You can also paste the content of each file into the Supabase SQL Editor.

---

## GitHub Actions secrets

Add these in your repo under **Settings → Secrets and variables → Actions**:

| Secret | Value |
|---|---|
| `AWS_DEPLOY_ROLE_ARN` | ARN of `talentscan-github-deploy-role` from stack 02 output |
| `AWS_REGION` | `ap-south-1` |
| `DOMAIN_NAME` | `yourdomain.com` |
| `FRONTEND_BUCKET_NAME` | From stack 02 output `FrontendBucketName` |
| `CF_DISTRIBUTION_ID` | From stack 04 output `CloudFrontDistributionId` |
| `VITE_SUPABASE_URL` | `https://xxxx.supabase.co` |
| `VITE_SUPABASE_ANON_KEY` | Your Supabase anon key |
| `VITE_LIVEKIT_URL` | `wss://your-project.livekit.cloud` |

Get the deploy role ARN:
```bash
aws cloudformation describe-stacks \
  --stack-name talentscan-storage \
  --query "Stacks[0].Outputs[?OutputKey=='GitHubActionsDeployRoleArn'].OutputValue" \
  --output text --region ap-south-1
```

---

## Day-2 operations

### Redeploy after a code change

```bash
# CI does this automatically on push to main.
# To trigger manually:
./infrastructure/deploy.sh app
```

### Scale services

```bash
# Scale backend to 3 tasks:
aws ecs update-service \
  --cluster talentscan-production \
  --service backend \
  --desired-count 3 \
  --region ap-south-1
```

### View logs

```bash
# Tail all services:
aws logs tail /ecs/talentscan --follow --region ap-south-1

# Filter to one service:
aws logs tail /ecs/talentscan \
  --follow \
  --filter-pattern "[timestamp, level, message]" \
  --log-stream-name-prefix backend \
  --region ap-south-1
```

### Update a secret

```bash
# Update a single key (e.g. rotate the Gemini key):
aws secretsmanager get-secret-value \
  --secret-id talentscan/production \
  --query SecretString \
  --output text | \
  python3 -c "import json,sys; d=json.load(sys.stdin); d['GOOGLE_API_KEY']='NEW_KEY'; print(json.dumps(d))" | \
  xargs -I{} aws secretsmanager put-secret-value \
    --secret-id talentscan/production \
    --secret-string '{}'

# Then force ECS to restart and pick up the new secret:
aws ecs update-service \
  --cluster talentscan-production \
  --service backend \
  --force-new-deployment \
  --region ap-south-1
```

### Rollback

```bash
# Roll back to a previous image SHA:
aws cloudformation deploy \
  --template-file infrastructure/cloudformation/03-ecs.yml \
  --stack-name talentscan-ecs \
  --capabilities CAPABILITY_NAMED_IAM \
  --region ap-south-1 \
  --parameter-overrides \
    BackendImageUri=123456789012.dkr.ecr.ap-south-1.amazonaws.com/talentscan/backend:PREVIOUS_SHA \
    BackendDesiredCount=2 \
    WorkerDesiredCount=1
```

### Tear down everything

```bash
# Delete in reverse order
aws cloudformation delete-stack --stack-name talentscan-cdn    --region us-east-1
aws cloudformation delete-stack --stack-name talentscan-ecs    --region ap-south-1
aws cloudformation delete-stack --stack-name talentscan-storage --region ap-south-1
aws cloudformation delete-stack --stack-name talentscan-network --region ap-south-1

# Empty the S3 bucket first (CloudFormation cannot delete non-empty buckets)
BUCKET=$(aws cloudformation describe-stacks \
  --stack-name talentscan-storage \
  --query "Stacks[0].Outputs[?OutputKey=='FrontendBucketName'].OutputValue" \
  --output text --region ap-south-1)
aws s3 rm "s3://$BUCKET" --recursive
```

---

## Cost estimate

| Resource | Type | Monthly |
|---|---|---|
| ECS Fargate (backend ×2 + 4 workers) | 512–1024 vCPU, 1–2 GB each | ~$35–55 |
| ALB | 1 LCU average | ~$18 |
| ElastiCache Redis | cache.t4g.micro | ~$12 |
| S3 + CloudFront | Static frontend | ~$3 |
| ECR | Image storage | ~$1 |
| Secrets Manager | 1 secret | ~$0.40 |
| CloudWatch Logs | 30-day retention | ~$2 |
| **Total** | | **~$70–90/mo** |

Supabase free tier (PostgreSQL + pgvector + Auth + Storage) covers early traffic.
Upgrade to Supabase Pro ($25/mo) when you hit 500MB database or 5GB storage.
