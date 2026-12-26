<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use JsonException;

/** What a request asks for. Each field is read as what it should be, or the request is refused. */
final class Request
{
    /** @param array<string, mixed> $fields */
    public function __construct(public readonly string $action, public readonly array $fields)
    {
    }

    public static function fromBody(string $action, int $maximumBytes): self
    {
        $length = filter_input(INPUT_SERVER, 'CONTENT_LENGTH', FILTER_VALIDATE_INT);
        if (is_int($length) && $length > $maximumBytes) {
            throw new BridgeRequestException('Żądanie jest zbyt duże.');
        }
        if (strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '')[0])) !== 'application/json') {
            throw new BridgeRequestException();
        }
        $body = file_get_contents('php://input', false, null, 0, $maximumBytes + 1);
        if (!is_string($body) || strlen($body) > $maximumBytes) {
            throw new BridgeRequestException('Żądanie jest zbyt duże.');
        }
        try {
            $fields = json_decode($body, true, 32, JSON_THROW_ON_ERROR);
        } catch (JsonException) {
            throw new BridgeRequestException();
        }
        // A JSON array is not a request body here: every action reads named fields.
        if (!is_array($fields) || ($fields !== [] && array_is_list($fields))) {
            throw new BridgeRequestException();
        }
        return new self($action, $fields);
    }

    public function id(string $name): int
    {
        return $this->optionalId($name) ?? throw new BridgeRequestException();
    }

    public function optionalId(string $name): ?int
    {
        return $this->whole($name, 1, PHP_INT_MAX);
    }

    public function number(string $name, int $default, int $least, int $most): int
    {
        return $this->whole($name, $least, $most) ?? $default;
    }

    public function text(string $name, ?string $default = null): string
    {
        $value = $this->fields[$name] ?? $default;
        return is_string($value) ? $value : throw new BridgeRequestException();
    }

    /** Nothing, when the field is absent or empty. */
    public function optionalText(string $name): ?string
    {
        $value = $this->text($name, '');
        return $value === '' ? null : $value;
    }

    public function flag(string $name, bool $default = false): bool
    {
        $value = $this->fields[$name] ?? $default;
        return is_bool($value) ? $value : throw new BridgeRequestException();
    }

    /**
     * The filters of a library view.
     *
     * @return array<string, string>
     */
    public function libraryFilters(): array
    {
        $filters = [];
        foreach (LibraryFilters::FILTERS as $name) {
            $filters[$name] = $this->text($name, '');
        }
        return $filters;
    }

    private function whole(string $name, int $least, int $most): ?int
    {
        $value = $this->fields[$name] ?? '';
        if ($value === '') {
            return null;
        }
        $number = is_int($value) || is_string($value)
            ? filter_var($value, FILTER_VALIDATE_INT, ['options' => ['min_range' => $least, 'max_range' => $most]])
            : false;
        return is_int($number) ? $number : throw new BridgeRequestException();
    }
}
