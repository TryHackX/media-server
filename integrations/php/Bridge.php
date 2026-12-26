<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDOException;
use RuntimeException;
use Throwable;

/** One request from its first check to its answer. What an action asks for is in Actions::TABLE; in which order it is asked, here. */
final class Bridge
{
    private const BODY_BYTES = 65536;
    /** What MySQL and MariaDB say when there is no connection, or no room for one more. */
    private const DATABASE_AWAY = [1040, 1203, 2002, 2003, 2006, 2013];

    private ?Context $context = null;
    private ?Identity $identity = null;
    private string $action = '';

    public function answer(): never
    {
        try {
            Response::json(200, $this->handle());
        } catch (Throwable $error) {
            $this->refuse($error);
        }
    }

    /** @return array<string, mixed> */
    private function handle(): array
    {
        $config = getenv('TRYHACKX_BRIDGE_CONFIG');
        if (!is_string($config)) {
            throw new RuntimeException('Brak prywatnej konfiguracji mostu.');
        }
        $action = $_GET['action'] ?? 'session';
        if (!is_string($action)) {
            throw new BridgeRequestException();
        }
        $this->action = $action;
        $this->context = new Context(BridgeConfigLoader::load($config));
        $rule = Actions::TABLE[$action] ?? null;
        $this->openSession($rule);
        return $rule !== null && $rule[1] === Actions::ANYONE ? $this->beforeSignIn($rule) : $this->signedIn($rule);
    }

    /** A session is opened for a browser that brings one, and for the sign-in page's first call, which is where one begins. */
    private function openSession(?array $rule): void
    {
        $brought = $_COOKIE[$this->context->sessionName()] ?? null;
        $need = $rule['session'] ?? null;
        if ($need !== 'none' && ($need === 'begins' || (is_string($brought) && $brought !== ''))) {
            $this->context->sessions->open((string) $this->context->config['session']['path']);
        } else {
            $_SESSION = [];
        }
    }

    /** @return array<string, mixed> */
    private function beforeSignIn(array $rule): array
    {
        $ladder = $rule['ladder'] ?? null;
        if ($ladder !== 'free') {
            $this->context->gate->admitVisitor('request', $ladder !== 'silent');
        }
        $this->assertMethod($rule);
        return $this->call($rule);
    }

    /** @return array<string, mixed> */
    private function signedIn(?array $rule): array
    {
        $context = $this->context;
        $identity = $this->identity = $context->sessionBridge->resume($_SESSION, session_id() ?: '', $context->userAgent, $context->sessions->idleSeconds);
        $context->sessions->renew($_SESSION);

        $ladder = $rule['ladder'] ?? null;
        if ($ladder === 'picture') {
            $context->gate->assertNotBlocked($identity);
        } elseif ($ladder !== 'free') {
            $context->gate->admitAccount($identity, 'request', $ladder !== 'silent');
        }
        if ($rule === null) {
            Response::json(404, ['error' => 'not_found']);
        }
        $this->assertMethod($rule);
        if ($rule[1] === Actions::ADMIN) {
            Access::assertAdmin($identity);
        }
        if ($rule[1] === Actions::PERSON && $identity->isGuest) {
            throw new BridgeAuthorizationException('To konto jest wspólne. Hasło i zabezpieczenia zmienia administrator.');
        }
        if (($rule['session'] ?? null) !== 'writes') {
            // PHP holds the session's file until the end of the request, and every other call of that browser waits for
            // it. The token is written before, so `session` and a later challenge only read it.
            $context->sessionBridge->csrfToken($_SESSION);
            session_write_close();
        }
        return $this->call($rule, $identity);
    }

    /** @return array<string, mixed> */
    private function call(array $rule, ?Identity $identity = null): array
    {
        [$method, , $class, $function] = $rule;
        if ($method === 'POST' && ($rule['session'] ?? null) !== 'none') {
            $this->context->sessionBridge->assertCsrf($_SESSION, $_SERVER['HTTP_X_CSRF_TOKEN'] ?? null);
        }
        $request = $method === 'POST'
            ? Request::fromBody($this->action, $rule['bytes'] ?? self::BODY_BYTES)
            : new Request($this->action, $_GET);
        return (new $class($this->context))->$function($request, ...($identity === null ? [] : [$identity]));
    }

    private function assertMethod(array $rule): void
    {
        $method = strtoupper($_SERVER['REQUEST_METHOD'] ?? 'GET');
        if ($method !== $rule[0] && ($method !== 'HEAD' || $rule[0] !== 'GET')) {
            header('Allow: ' . ($rule[0] === 'GET' ? 'GET, HEAD' : $rule[0]));
            Response::json(405, ['error' => 'method_not_allowed']);
        }
    }

    /** The refusals carry a sentence written for the reader; what is nobody's business goes to the log. */
    private function refuse(Throwable $error): never
    {
        $said = ['message' => $error->getMessage()];
        if ($error instanceof BridgeAuthenticationException) {
            Response::json(401, ['error' => 'authentication_required']);
        }
        if ($error instanceof BridgeAuthorizationException) {
            Response::json(403, ['error' => 'forbidden'] + $said);
        }
        if ($error instanceof BridgeCsrfException) {
            Response::json(403, ['error' => 'csrf_invalid'] + $said);
        }
        if ($error instanceof BridgeConfirmationException) {
            Response::json(403, ['error' => 'confirm_password'] + $said + ['two_factor' => $error->twoFactor]);
        }
        if ($error instanceof BridgeAccountStateException) {
            // Not 401: the page takes that for the end of a session.
            Response::json(403, ['error' => $error->state] + $said);
        }
        if ($error instanceof CatalogItemNotFoundException) {
            Response::json(404, ['error' => 'media_not_found'] + $said);
        }
        if ($error instanceof BridgeRateLimitException) {
            if ($error->reason !== '' && $this->context !== null) {
                // An account's under another name than fail2ban reads: the whole house shares the address.
                $this->context->gate->log(($this->identity === null ? '' : 'account_') . ($error->reason === 'blocked' ? 'blocked' : 'paused'), $this->action);
            }
            if ($error->retryAfter > 0) {
                header('Retry-After: ' . $error->retryAfter);
            }
            Response::json(429, ['error' => 'rate_limited'] + $said + ($error->retryAfter > 0 ? ['retry_after' => $error->retryAfter] : []));
        }
        if ($error instanceof BridgeCaptchaRequiredException) {
            // Nothing is wrong with the request: it may go on once a person proves to be there.
            $bridge = $this->context?->sessionBridge;
            $token = session_status() === PHP_SESSION_ACTIVE ? $bridge?->csrfToken($_SESSION) : $bridge?->storedCsrfToken($_SESSION ?? []);
            Response::json(428, ['error' => 'captcha_required'] + $said + ['captcha' => $error->challenge] + ($token === null ? [] : ['csrf_token' => $token]));
        }
        if ($error instanceof BridgeUnavailableException) {
            header('Retry-After: 30');
            Response::json(503, ['error' => 'unavailable'] + $said);
        }
        if ($error instanceof BridgeRequestException) {
            Response::json(422, ['error' => 'invalid_request'] + $said);
        }
        error_log('TryHackX bridge failure: ' . $error::class . ': ' . $error->getMessage());
        if ($error instanceof PDOException && in_array($error->getCode(), ['42S02', '42S22'], true)) {
            Response::json(503, ['error' => 'schema_outdated', 'message' => 'Baza danych nie jest zaktualizowana. Administrator musi dokończyć aktualizację.']);
        }
        if ($error instanceof PDOException && in_array((int) ($error->errorInfo[1] ?? 0), self::DATABASE_AWAY, true)) {
            header('Retry-After: 30');
            Response::json(503, ['error' => 'unavailable', 'message' => 'Baza danych nie odpowiada. Spróbuj za chwilę.']);
        }
        Response::json(500, ['error' => 'internal_error']);
    }
}
