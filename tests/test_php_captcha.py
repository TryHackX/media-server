"""Captcha providers (CaptchaGuard) and our own proof of work (ProofOfWork).

No network: third-party verification goes through an injected transport that
records what it was sent and answers like the provider would.
"""
from __future__ import annotations

from php_runner import php

PRELUDE = r"""
$db = new PDO('sqlite::memory:', null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$db->exec('CREATE TABLE captcha_spent (challenge CHAR(64) PRIMARY KEY, expires_at INTEGER NOT NULL)');
$now = 1800000000;
$clock = function () use (&$now): int { return $now; };
$pow = new ProofOfWork($db, str_repeat('k', 32), 2000, $clock);
function solve(array $c): string {
    for ($n = 0; $n <= $c['maxnumber']; $n++) {
        if (hash('sha256', $c['salt'] . $n) === $c['challenge']) {
            return base64_encode(json_encode(['algorithm' => $c['algorithm'], 'challenge' => $c['challenge'],
                'number' => $n, 'salt' => $c['salt'], 'signature' => $c['signature']]));
        }
    }
    throw new RuntimeException('unsolved');
}
"""


def _php(body: str, **data) -> dict:
    return php(PRELUDE + body, needs="pdo_sqlite", **data)


def test_pow_solution_is_accepted_once() -> None:
    result = _php(
        r"""
        $c = $pow->challenge();
        $token = solve($c);
        out(['shape' => array_keys($c), 'max' => $c['maxnumber'],
            'first' => $pow->verify($token), 'replay' => $pow->verify($token)]);
        """,
    )
    assert result["shape"] == ["algorithm", "challenge", "salt", "maxnumber", "signature"]
    assert result["max"] == 2000
    assert result["first"] is True
    assert result["replay"] is False, "a spent challenge must not be accepted again"


def test_pow_rejects_expired_forged_and_wrong_answers() -> None:
    result = _php(
        r"""
        $c = $pow->challenge();
        $token = solve($c);
        $decoded = json_decode(base64_decode($token), true);
        $wrong = base64_encode(json_encode(['number' => $decoded['number'] + 1] + $decoded));
        $forged = base64_encode(json_encode(['signature' => hash_hmac('sha256', $c['challenge'], 'other')] + $decoded));
        // A challenge of its own making: right answer, but not signed by us.
        $salt = bin2hex(random_bytes(12)) . '.' . ($now + 60) . '.';
        $own = ['algorithm' => 'SHA-256', 'challenge' => hash('sha256', $salt . 5), 'salt' => $salt,
            'maxnumber' => 10, 'signature' => str_repeat('0', 64)];
        $other = new ProofOfWork($db, str_repeat('x', 32), 2000, $clock);
        // Signed with the right key, for a day from now: longer than any puzzle is given.
        $farSalt = bin2hex(random_bytes(12)) . '.' . ($now + 86400) . '.';
        $far = ['algorithm' => 'SHA-256', 'challenge' => hash('sha256', $farSalt . 5), 'salt' => $farSalt, 'maxnumber' => 10,
            'signature' => hash_hmac('sha256', hash('sha256', $farSalt . 5), str_repeat('k', 32))];
        $late = solve($pow->challenge());
        $answers = [
            'wrong' => $pow->verify($wrong),
            'forged' => $pow->verify($forged),
            'own' => $pow->verify(solve($own)),
            'other_key' => $other->verify($token),
            'too_far' => $pow->verify(solve($far)),
            'garbage' => $pow->verify('not base64 json'),
            'empty' => $pow->verify(''),
            // Last: the right answer to the same puzzle, so that none of the above failed for its age.
            'good' => $pow->verify($token),
        ];
        $now += ProofOfWork::TTL_SECONDS + 1;
        out($answers + ['expired' => $pow->verify($late)]);
        """,
    )
    assert result.pop("good") is True
    assert result == dict.fromkeys(["wrong", "forged", "own", "other_key", "too_far", "garbage", "empty", "expired"], False)


def test_pow_rejects_an_expiry_pushed_into_the_future() -> None:
    # The expiry sits in the salt; a client that moves it must also change the
    # challenge, which the signature then no longer covers.
    result = _php(
        r"""
        $c = $pow->challenge();
        $d = json_decode(base64_decode(solve($c)), true);
        $parts = explode('.', $d['salt']);
        $d['salt'] = $parts[0] . '.' . ((int) $parts[1] + 86400) . '.';
        out(['moved' => $pow->verify(base64_encode(json_encode($d)))]);
        """,
    )
    assert result["moved"] is False


def test_pow_difficulty_is_clamped() -> None:
    assert php("out(array_map(ProofOfWork::clampMaxNumber(...), ['5', '99999999', null, '300000']));") == [1000, 10000000, 200000, 300000]


def _guard(settings: dict, body: str) -> dict:
    return _php("""
    $sent = [];
    $answer = null;
    $transport = function (string $url, array $fields) use (&$sent, &$answer): ?array {
        $sent[] = ['url' => $url, 'fields' => $fields];
        return $answer;
    };
    $guard = new CaptchaGuard($data['settings'], $pow, $transport);
    """ + body, settings=settings)


V3 = {
    "captcha_provider": "recaptcha_v3",
    "captcha_site_key_recaptcha_v3": "site-v3",
    "captcha_secret_key_recaptcha_v3": "secret-v3",
    "captcha_site_key_turnstile": "site-ts",
    "captcha_secret_key_turnstile": "secret-ts",
    "captcha_v3_min_score": "0.7",
}


def test_recaptcha_v3_checks_score_and_action() -> None:
    result = _guard(
        V3,
        r"""
        $results = [];
        foreach ([
            'good' => ['success' => true, 'score' => 0.9, 'action' => 'login'],
            'edge' => ['success' => true, 'score' => 0.7, 'action' => 'login'],
            'low' => ['success' => true, 'score' => 0.3, 'action' => 'login'],
            'other_action' => ['success' => true, 'score' => 0.9, 'action' => 'register'],
            'no_score' => ['success' => true, 'action' => 'login'],
            'failed' => ['success' => false, 'score' => 0.9, 'action' => 'login'],
        ] as $name => $reply) {
            $answer = $reply;
            $results[$name] = $guard->verify('recaptcha_v3', 'token', '203.0.113.9', 'login');
        }
        $answer = null;
        try { $guard->verify('recaptcha_v3', 'token', '::1', 'login'); $results['down'] = 'accepted'; }
        catch (RuntimeException) { $results['down'] = 'refused'; }
        out($results + ['sent' => $sent[0], 'min' => $guard->minScore()]);
        """,
    )
    assert result["good"] is True and result["edge"] is True
    assert result["low"] is False, "below the minimum score"
    assert result["other_action"] is False, "a token minted for another form"
    assert result["no_score"] is False, "a v2 key pasted under v3 answers without a score"
    assert result["failed"] is False
    assert result["down"] == "refused", "an unreachable provider must not let the request through"
    assert result["min"] == 0.7
    assert result["sent"]["url"] == "https://www.google.com/recaptcha/api/siteverify"
    assert result["sent"]["fields"] == {"secret": "secret-v3", "response": "token", "remoteip": "203.0.113.9"}


def test_each_provider_keeps_its_own_keys() -> None:
    result = _guard(
        V3,
        r"""
        $answer = ['success' => true];
        $ok = $guard->verify('turnstile', 'tok', 'not-an-ip', 'login');
        out([
            'provider' => $guard->provider(),
            'site' => $guard->siteKey(),
            'turnstile_site' => $guard->siteKey('turnstile'),
            'turnstile_ok' => $ok,
            'turnstile_sent' => $sent[0],
            'unconfigured' => $guard->verify('hcaptcha', 'tok', '::1', 'login'),
        ]);
        """,
    )
    assert result["provider"] == "recaptcha_v3"
    assert result["site"] == "site-v3" and result["turnstile_site"] == "site-ts"
    assert result["turnstile_ok"] is True
    assert result["turnstile_sent"]["url"].startswith("https://challenges.cloudflare.com/")
    assert result["turnstile_sent"]["fields"] == {"secret": "secret-ts", "response": "tok"}
    assert result["unconfigured"] is False, "a provider without keys verifies nothing"


def test_sign_in_falls_back_to_proof_of_work() -> None:
    result = _guard(
        {"captcha_provider": "hcaptcha", "captcha_site_key_hcaptcha": "only-site",
         "captcha_protect_registration": "1", "captcha_protect_login": "1"},
        r"""
        $none = new CaptchaGuard(['captcha_provider' => 'none'], $pow, $transport);
        $powOnly = new CaptchaGuard(['captcha_provider' => 'pow', 'captcha_login_mode' => 'always'], $pow, $transport);
        $token = solve($pow->challenge());
        out([
            'half_configured' => $guard->isConfigured(),
            'half_protects' => $guard->protects('register'),
            'half_step_up' => $guard->signInProvider(),
            'legacy_mode' => $guard->loginMode(),
            'none_step_up' => $none->signInProvider(),
            'none_mode' => $none->loginMode(),
            'pow_protects_login' => $powOnly->protects('login'),
            'pow_verifies' => $powOnly->verify('pow', $token, '::1', 'login'),
            'no_network' => count($sent),
        ]);
        """,
    )
    assert result["half_configured"] is False
    assert result["half_protects"] is False, "half-configured protection fails open"
    assert result["half_step_up"] == "pow"
    assert result["legacy_mode"] == "always", "the old 'protect sign-in' box reads as 'always'"
    assert result["none_step_up"] == "pow"
    assert result["none_mode"] == "after"
    assert result["pow_protects_login"] is True
    assert result["pow_verifies"] is True
    assert result["no_network"] == 0


def test_a_provider_is_tried_before_it_is_saved_and_only_when_something_about_it_changes() -> None:
    result = _guard(
        {"captcha_provider": "turnstile", "captcha_site_key_turnstile": "site-ts", "captcha_secret_key_turnstile": "secret-ts"},
        r"""
        $try = function (array $changes, ?array $says) use ($guard, &$answer, &$sent): array {
            [$answer, $before] = [$says, count($sent)];
            try { $guard->assertUsable($changes); $said = 'saved'; }
            catch (\TryHackX\Media\Integration\BridgeRequestException $e) { $said = $e->getMessage(); }
            return [$said, count($sent) - $before];
        };
        $keys = ['captcha_provider' => 'hcaptcha', 'captcha_site_key_hcaptcha' => 'site-h', 'captcha_secret_key_hcaptcha' => 'secret-h'];
        $fine = ['success' => false, 'error-codes' => ['invalid-input-response']];
        out([
            'same' => $try(['captcha_provider' => 'turnstile', 'captcha_site_key_turnstile' => 'site-ts', 'download_rate_limit' => 5], null),
            'without_keys' => $try(['captcha_provider' => 'hcaptcha'], null),
            'own' => $try(['captcha_provider' => 'pow'], null),
            'silent' => $try($keys, null),
            'unknown_secret' => $try($keys, ['success' => false, 'error-codes' => ['invalid-input-secret']]),
            'fine' => $try($keys, $fine),
            'new_secret' => $try(['captcha_secret_key_turnstile' => 'another'], $fine),
            'asked_with' => end($sent)['fields'],
        ]);
        """,
    )
    assert result["same"] == result["without_keys"] == result["own"] == ["saved", 0]
    assert result["silent"][0].startswith("Ten dostawca nie odpowiada serwerowi") and result["silent"][1] == 1
    assert result["unknown_secret"][0].startswith("Dostawca nie zna tego klucza tajnego")
    assert result["fine"] == result["new_secret"] == ["saved", 1]
    assert result["asked_with"] == {"secret": "another", "response": "test"}


def test_an_unreachable_provider_is_a_refusal_the_bridge_can_explain() -> None:
    """Not an open door, and not "internal error" either: the bridge answers 503 with the message."""
    result = _guard(
        {"captcha_provider": "turnstile", "captcha_site_key_turnstile": "site-ts",
         "captcha_secret_key_turnstile": "secret-ts", "captcha_protect_registration": "1"},
        r"""
        $out = [];
        foreach ([null, ['success' => false, 'error-codes' => ['invalid-input-secret']]] as $answer) {
            try { $guard->verify('turnstile', 'token', '::1', 'register'); $out[] = 'passed'; }
            catch (\TryHackX\Media\Integration\BridgeUnavailableException $e) { $out[] = $e->getMessage(); }
        }
        out(['said' => $out]);
        """,
    )
    assert result["said"] == ["Usługa weryfikacji antybotowej nie odpowiada. Spróbuj ponownie za chwilę."] * 2
