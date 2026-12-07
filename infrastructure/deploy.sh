#!/usr/bin/env bash
# =============================================================================
# TalentScan AI — CloudFormation Deploy Script
# =============================================================================
# Usage:
#   First deploy (all 4 stacks):
#     ./infrastructure/deploy.sh bootstrap
#
#   Redeploy after a code change (builds image, updates ECS only):
#     ./infrastructure/deploy.sh app
#
#   Update a single stack:
#     ./infrastructure/deploy.sh stack 01-network
#     ./infrastructure/deploy.sh stack 02-storage
#     ./infrastructure/deploy.sh stack 03-ecs
#     ./infrastructure/deploy.sh stack 04-cdn
# =============================================================================
set -euo pipefail

# ── Configuration ─────────────────────────────────────────────────────────────
PROJECT_NAME="${PROJECT_NAME:-talentscan}"
ENVIRONMENT="${ENVIRONMENT:-production}"
AWS_REGION="${AWS_REGION:-ap-south-1}"
AWS_ACCOUNT="${AWS_ACCOUNT:-$(aws sts get-caller-identity --query Account --output text)}"
ECR_REGISTRY="$AWS_ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com"

# Your domain (edit before first deploy)
DOMAIN_NAME="${DOMAIN_NAME:-yourdomain.com}"
API_SUBDOMAIN="${API_SUBDOMAIN:-api}"

# CloudFront cert must be in us-east-1 regardless of app region.
# After running bootstrap once, fill this in from stack 04-cdn output.
CF_CERT_ARN="${CF_CERT_ARN:-}"

# ── Helper ────────────────────────────────────────────────────────────────────
log() { echo -e "\033[1;34m[deploy]\033[0m $*"; }
err() { echo -e "\033[1;31m[error]\033[0m $*" >&2; exit 1; }

require_env() {
  for var in "$@"; do
    [[ -z "${!var:-}" ]] && err "Required env var $var is not set." || true
  done
}

deploy_stack() {
  local template="$1"
  local stack_name="$2"
  shift 2
  local params=("$@")

  log "Deploying stack: $stack_name"

  aws cloudformation deploy \
    --template-file "infrastructure/cloudformation/${template}" \
    --stack-name "$stack_name" \
    --capabilities CAPABILITY_NAMED_IAM \
    --region "$AWS_REGION" \
    --parameter-overrides \
        ProjectName="$PROJECT_NAME" \
        Environment="$ENVIRONMENT" \
        "${params[@]}" \
    --no-fail-on-empty-changeset

  log "Stack $stack_name deployed successfully."
}

get_output() {
  local stack="$1"
  local key="$2"
  aws cloudformation describe-stacks \
    --stack-name "$stack" \
    --region "$AWS_REGION" \
    --query "Stacks[0].Outputs[?OutputKey=='$key'].OutputValue" \
    --output text
}

build_and_push_backend() {
  log "Building backend Docker image..."
  aws ecr get-login-password --region "$AWS_REGION" | \
    docker login --username AWS --password-stdin "$ECR_REGISTRY"

  local image_uri="$ECR_REGISTRY/$PROJECT_NAME/backend"
  local git_sha
  git_sha="$(git rev-parse --short HEAD 2>/dev/null || echo "latest")"

  docker build \
    --platform linux/amd64 \
    -t "$image_uri:$git_sha" \
    -t "$image_uri:latest" \
    -f backend/Dockerfile \
    .

  docker push "$image_uri:$git_sha"
  docker push "$image_uri:latest"

  log "Backend image pushed: $image_uri:$git_sha"
  echo "$image_uri:$git_sha"
}

build_and_push_frontend() {
  local api_url="$1"
  local supabase_url="$2"
  local supabase_anon_key="$3"
  local livekit_url="$4"

  log "Building frontend Docker image..."
  aws ecr get-login-password --region "$AWS_REGION" | \
    docker login --username AWS --password-stdin "$ECR_REGISTRY"

  local image_uri="$ECR_REGISTRY/$PROJECT_NAME/frontend"
  local git_sha
  git_sha="$(git rev-parse --short HEAD 2>/dev/null || echo "latest")"

  docker build \
    --platform linux/amd64 \
    --build-arg VITE_API_URL="$api_url" \
    --build-arg VITE_SUPABASE_URL="$supabase_url" \
    --build-arg VITE_SUPABASE_ANON_KEY="$supabase_anon_key" \
    --build-arg VITE_LIVEKIT_URL="$livekit_url" \
    -t "$image_uri:$git_sha" \
    -t "$image_uri:latest" \
    -f frontend/Dockerfile \
    frontend/

  docker push "$image_uri:$git_sha"
  docker push "$image_uri:latest"
  log "Frontend image pushed: $image_uri:$git_sha"
}

upload_frontend_to_s3() {
  local bucket_name="$1"
  local cf_dist_id="$2"
  local api_url="$3"
  local supabase_url="$4"
  local supabase_anon_key="$5"
  local livekit_url="$6"

  log "Building frontend static assets..."
  cd frontend
  npm ci --silent

  VITE_API_URL="$api_url" \
  VITE_SUPABASE_URL="$supabase_url" \
  VITE_SUPABASE_ANON_KEY="$supabase_anon_key" \
  VITE_LIVEKIT_URL="$livekit_url" \
    npm run build

  cd ..

  log "Uploading to S3 bucket: $bucket_name"
  aws s3 sync frontend/dist/ "s3://$bucket_name" \
    --delete \
    --cache-control "public,max-age=31536000,immutable" \
    --exclude "index.html"

  # index.html must not be cached — browsers always fetch the latest
  aws s3 cp frontend/dist/index.html "s3://$bucket_name/index.html" \
    --cache-control "no-cache,no-store,must-revalidate"

  log "Invalidating CloudFront cache..."
  aws cloudfront create-invalidation \
    --distribution-id "$cf_dist_id" \
    --paths "/*" \
    --region us-east-1
}

force_redeploy_ecs() {
  log "Force redeploying all ECS services..."
  local cluster="$PROJECT_NAME-$ENVIRONMENT"
  for svc in backend worker-screening worker-ingestor beat worker-livekit-agent; do
    aws ecs update-service \
      --cluster "$cluster" \
      --service "$svc" \
      --force-new-deployment \
      --region "$AWS_REGION" \
      --no-cli-pager
    log "  → $svc redeploying"
  done
}

# ── Commands ──────────────────────────────────────────────────────────────────

cmd_bootstrap() {
  log "=== BOOTSTRAP: deploying all 4 stacks for the first time ==="

  # Validate required secrets are set
  require_env \
    GOOGLE_API_KEY \
    SUPABASE_URL \
    SUPABASE_ANON_KEY \
    SUPABASE_SERVICE_ROLE_KEY \
    SUPABASE_JWT_SECRET \
    DATABASE_URL

  # 1. Network
  deploy_stack "01-network.yml" "$PROJECT_NAME-network" \
    "DomainName=$DOMAIN_NAME" \
    "ApiSubdomain=$API_SUBDOMAIN"

  local alb_dns_early
  alb_dns_early=$(get_output "$PROJECT_NAME-network" "LoadBalancerDNS")
  ALLOWED_ORIGINS="http://$alb_dns_early"

  # 2. Storage + secrets (build image first so ECR repo exists)
  # Note: REDIS_URL in the secret is set automatically from ElastiCache endpoint
  deploy_stack "02-storage.yml" "$PROJECT_NAME-storage" \
    "GoogleApiKey=${GOOGLE_API_KEY}" \
    "SupabaseUrl=${SUPABASE_URL}" \
    "SupabaseAnonKey=${SUPABASE_ANON_KEY}" \
    "SupabaseServiceRoleKey=${SUPABASE_SERVICE_ROLE_KEY}" \
    "SupabaseJwtSecret=${SUPABASE_JWT_SECRET}" \
    "DatabaseUrl=${DATABASE_URL}" \
    "AllowedOrigins=${ALLOWED_ORIGINS}" \
    "GithubPat=${GITHUB_PAT:-}" \
    "JsearchApiKey=${JSEARCH_API_KEY:-}" \
    "LivekitUrl=${LIVEKIT_URL:-}" \
    "LivekitApiKey=${LIVEKIT_API_KEY:-}" \
    "LivekitApiSecret=${LIVEKIT_API_SECRET:-}"

  # Build + push backend image
  local backend_image
  backend_image=$(build_and_push_backend)

  # 3. ECS (needs image URI)
  deploy_stack "03-ecs.yml" "$PROJECT_NAME-ecs" \
    "BackendImageUri=$backend_image" \
    "BackendDesiredCount=2" \
    "WorkerDesiredCount=1"

  local alb_dns
  alb_dns=$(get_output "$PROJECT_NAME-network" "LoadBalancerDNS")
  local bucket_name
  bucket_name=$(get_output "$PROJECT_NAME-storage" "FrontendBucketName")

  local s3_website_url
  s3_website_url="http://${bucket_name}.s3-website.${AWS_REGION}.amazonaws.com"

  log "=================================================================="
  log "Bootstrap complete!"
  log "ALB URL:        http://$alb_dns"
  log "S3 Website URL: $s3_website_url"
  log "=================================================================="
}

cmd_app() {
  log "=== APP DEPLOY: build image, update ECS, sync frontend ==="

  require_env \
    SUPABASE_URL \
    SUPABASE_ANON_KEY \
    LIVEKIT_URL

  local backend_image
  backend_image=$(build_and_push_backend)

  # Update the ECS stack with the new image URI (registers new task defs)
  deploy_stack "03-ecs.yml" "$PROJECT_NAME-ecs" \
    "BackendImageUri=$backend_image" \
    "BackendDesiredCount=2" \
    "WorkerDesiredCount=1"

  force_redeploy_ecs

  local alb_dns
  alb_dns=$(get_output "$PROJECT_NAME-network" "LoadBalancerDNS")
  local bucket_name
  bucket_name=$(get_output "$PROJECT_NAME-storage" "FrontendBucketName")
  local cf_dist_id
  cf_dist_id=$(get_output "$PROJECT_NAME-cdn" "CloudFrontDistributionId" 2>/dev/null || echo "")

  upload_frontend_to_s3 \
    "$bucket_name" \
    "$cf_dist_id" \
    "https://$API_SUBDOMAIN.$DOMAIN_NAME" \
    "$SUPABASE_URL" \
    "$SUPABASE_ANON_KEY" \
    "${LIVEKIT_URL:-}"

  log "=== Deploy complete ==="
}

cmd_stack() {
  local stack_num="${1:-}"
  [[ -z "$stack_num" ]] && err "Usage: deploy.sh stack <01|02|03|04>"

  case "$stack_num" in
    01-network|01)
      deploy_stack "01-network.yml" "$PROJECT_NAME-network" \
        "DomainName=$DOMAIN_NAME" "ApiSubdomain=$API_SUBDOMAIN"
      ;;
    02-storage|02)
      require_env GOOGLE_API_KEY SUPABASE_URL SUPABASE_SERVICE_ROLE_KEY DATABASE_URL
      deploy_stack "02-storage.yml" "$PROJECT_NAME-storage" \
        "GoogleApiKey=${GOOGLE_API_KEY}" \
        "SupabaseUrl=${SUPABASE_URL}" \
        "SupabaseAnonKey=${SUPABASE_ANON_KEY:-}" \
        "SupabaseServiceRoleKey=${SUPABASE_SERVICE_ROLE_KEY}" \
        "SupabaseJwtSecret=${SUPABASE_JWT_SECRET:-}" \
        "DatabaseUrl=${DATABASE_URL}" \
        "AllowedOrigins=${ALLOWED_ORIGINS:-https://$DOMAIN_NAME}" \
        "GithubPat=${GITHUB_PAT:-}" \
        "JsearchApiKey=${JSEARCH_API_KEY:-}" \
        "LivekitUrl=${LIVEKIT_URL:-}" \
        "LivekitApiKey=${LIVEKIT_API_KEY:-}" \
        "LivekitApiSecret=${LIVEKIT_API_SECRET:-}"
      ;;
    03-ecs|03)
      local backend_image
      backend_image=$(build_and_push_backend)
      deploy_stack "03-ecs.yml" "$PROJECT_NAME-ecs" \
        "BackendImageUri=$backend_image" \
        "BackendDesiredCount=2" "WorkerDesiredCount=1"
      ;;
    04-cdn|04)
      [[ -z "$CF_CERT_ARN" ]] && err "CF_CERT_ARN is required for stack 04-cdn"
      deploy_stack "04-cdn.yml" "$PROJECT_NAME-cdn" \
        "DomainName=$DOMAIN_NAME" \
        "CloudFrontCertificateArn=$CF_CERT_ARN"
      ;;
    *) err "Unknown stack: $stack_num. Use 01, 02, 03, or 04." ;;
  esac
}

# ── Entry point ───────────────────────────────────────────────────────────────
case "${1:-}" in
  bootstrap) cmd_bootstrap ;;
  app)       cmd_app ;;
  stack)     cmd_stack "${2:-}" ;;
  *)
    echo "Usage: $0 <bootstrap|app|stack <01|02|03|04>>"
    echo ""
    echo "  bootstrap   Deploy all 4 CloudFormation stacks for the first time"
    echo "  app         Build new image, update ECS task defs, sync frontend to S3"
    echo "  stack N     Deploy or update a single stack (01-04)"
    exit 1
    ;;
esac
