#!/usr/bin/env bash
# Only called after all six experimental images have been signed and attested.
set -euo pipefail
[[ $GITHUB_REPOSITORY == projectbluefin/dakota && $GITHUB_REF == refs/heads/sysext-test && $GITHUB_EVENT_NAME == push ]]
[[ $GENERATION == "$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" ]]
[[ $GENERATION =~ ^[0-9a-f]{40}-[0-9]+-[0-9]+$ ]]
identity=https://github.com/projectbluefin/dakota/.github/workflows/sysext-test.yml@refs/heads/sysext-test
export REGISTRY_AUTH_FILE="$HOME/.docker/config.json"
# Bridges move first. A new bridge can migrate to the previous modular
# generation, but an old bridge cannot carry software into a new one.
releases=(dakota:sysext-bootstrap dakota-gaming:sysext-bootstrap dakota-nvidia:sysext-bootstrap
          dakota-nvidia-gaming:sysext-bootstrap dakota:sysext-test dakota-ogc:sysext-test)
# Bind both verification steps to the exact same ordered set of receipts. Never
# promote a digest re-read from disk unless both step outputs match it.
batch=$GENERATION
declare -A digests
for release in "${releases[@]}"; do
    name=${release%:*} tag=${release#*:}
    image=ghcr.io/projectbluefin/$name
    receipt="$RUNNER_TEMP/receipts/digest-$GENERATION-$name-$tag/digest.json"
    digest=$(jq -er --arg image "$image" --arg tag "$tag" --arg generation "$GENERATION" \
        'select(.image == $image and .tag == $tag and .generation == $generation) | .digest' "$receipt")
    [[ $digest =~ ^sha256:[a-f0-9]{64}$ ]]
    digests[$release]=$digest
    batch+=" $image:$tag@$digest"
done

case ${1:?expected signatures, consistency or promote} in
    signatures)
        for release in "${releases[@]}"; do
            cosign verify --new-bundle-format=false --certificate-identity "$identity" \
                --certificate-github-workflow-sha "$GITHUB_SHA" \
                --certificate-oidc-issuer https://token.actions.githubusercontent.com \
                "ghcr.io/projectbluefin/${release%:*}@${digests[$release]}"
        done
        echo "digests=$batch" >> "$GITHUB_OUTPUT"
        ;;
    consistency)
        [[ ${SIGNED_DIGESTS:?} == "$batch" ]]
        for release in "${releases[@]}"; do
            skopeo inspect --no-tags "docker://ghcr.io/projectbluefin/$release-$GENERATION" | \
                jq -e --arg sha "$GITHUB_SHA" --arg digest "${digests[$release]}" \
                    '.Digest == $digest and .Labels["org.opencontainers.image.revision"] == $sha'
        done
        echo "digests=$batch" >> "$GITHUB_OUTPUT"
        ;;
    promote)
        [[ ${SIGNED_DIGESTS:?} == "$batch" && ${CHECKED_DIGESTS:?} == "$batch" ]]
        test "$(gh api repos/projectbluefin/dakota/git/ref/heads/sysext-test --jq .object.sha)" = "$GITHUB_SHA"
        # GHCR changes one reference at a time. Report only confirmed moves,
        # including earlier successes if a later tag fails.
        for release in "${releases[@]}"; do
            image=ghcr.io/projectbluefin/${release%:*}
            tag=${release#*:}
            digest=${digests[$release]}
            skopeo copy --preserve-digests "docker://$image@$digest" "docker://$image:$tag"
            actual=$(skopeo inspect --no-tags "docker://$image:$tag" | jq -er .Digest)
            test "$actual" = "$digest"
            printf -- '- %s:%s → %s@%s\n' "$image" "$tag" "$image" "$digest" >> "$RUNNER_TEMP/promoted-tags"
        done
        ;;
    *) exit 2 ;;
esac
