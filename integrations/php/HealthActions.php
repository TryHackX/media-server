<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** For a watcher from outside (docs/PUBLIC-EXPOSURE.md): whether the site, its database and the media service answer, and nothing more. */
final class HealthActions
{
    public function __construct(private readonly Context $context)
    {
    }

    /** @return array<string, mixed> */
    public function check(): array
    {
        if (!$this->context->service()->isAlive()) {
            Response::json(503, ['status' => 'down']);
        }
        return ['status' => 'up'];
    }
}
