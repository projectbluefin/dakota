#!/usr/bin/env bash
# Only called after all three experimental images have been signed and attested.
set -euo pipefail
[[ $GITHUB_REPOSITORY == projectbluefin/dakota && $GITHUB_REF == refs/heads/sysext-test && $GITHUB_EVENT_NAME == push ]]
[[ $GENERATION == "$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" ]]
[[ $GENERATION =~ ^[0-9a-f]{40}-[0-9]+-[0-9]+$ ]]
identity=https://github.com/projectbluefin/dakota/.github/workflows/sysext-test.yml@refs/heads/sysext-test
export REGISTRY_AUTH_FILE="$HOME/.docker/config.json"
images=(dakota dakota-ogc dakota-nvidia-gaming)
declare -A digests
for name in "${images[@]}"; do
    image=ghcr.io/projectbluefin/$name
    receipt="$RUNNER_TEMP/receipts/digest-$GENERATION-$name/digest.json"
    digest=$(jq -er --arg image "$image" --arg generation "$GENERATION" \
        'select(.image == $image and .generation == $generation) | .digest' "$receipt")
    [[ $digest =~ ^sha256:[a-f0-9]{64}$ ]]
    cosign verify --new-bundle-format=false --certificate-identity "$identity" \
        --certificate-github-workflow-sha "$GITHUB_SHA" \
        --certificate-oidc-issuer https://token.actions.githubusercontent.com "$image@$digest"
    digests[$name]=$digest
done

# Refuse receipts from another build, including a prior attempt of this SHA.
for name in "${images[@]}"; do
    skopeo inspect --no-tags "docker://ghcr.io/projectbluefin/$name:sysext-$GENERATION" | \
        jq -e --arg sha "$GITHUB_SHA" --arg digest "${digests[$name]}" \
            '.Digest == $digest and .Labels["org.opencontainers.image.revision"] == $sha'
done

# GHCR changes one reference at a time. Record each verified move separately.
test "$(gh api repos/projectbluefin/dakota/git/ref/heads/sysext-test --jq .object.sha)" = "$GITHUB_SHA"
printf 'Generation tag: sysext-%s\n\n' "$GENERATION" >> "$GITHUB_STEP_SUMMARY"
for name in "${images[@]}"; do
    image=ghcr.io/projectbluefin/$name
    tag=sysext-test
    if [[ $name == dakota-nvidia-gaming ]]; then tag=sysext-bootstrap; fi
    digest=${digests[$name]}
    skopeo copy --preserve-digests "docker://$image@$digest" "docker://$image:$tag"
    actual=$(skopeo inspect --no-tags "docker://$image:$tag" | jq -er .Digest)
    test "$actual" = "$digest"
    printf -- '- %s:%s → %s@%s\n' "$image" "$tag" "$image" "$digest" >> "$GITHUB_STEP_SUMMARY"
done
