<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** Links for people without an account: opening one, and handing them out. */
final class GuestActions
{
    private readonly GuestLinks $links;

    public function __construct(private readonly Context $context)
    {
        $this->links = new GuestLinks($context->database);
    }

    /** @return array<string, mixed> */
    public function open(Request $request): array
    {
        return ['guest' => $this->links->open($request->text('token', ''), $request->optionalText('password'))];
    }

    /** @return array<string, mixed> */
    public function file(Request $request): array
    {
        return ['transfer' => $this->links->transfer(
            $request->text('token'),
            $request->id('media_item_id'),
            $request->flag('inline', true),
            $this->context->transfers(),
            $request->optionalText('pass')
        )];
    }

    /** @return array<string, mixed> */
    public function mine(Request $request, Identity $identity): array
    {
        $mine = $this->links->mine($identity);
        return $mine + ['truncated' => $mine['total'] > count($mine['links'])];
    }

    public function create(Request $request, Identity $identity): never
    {
        (new Access($this->context->database))->assertCanShare($identity);
        $this->context->gate->admitAccount($identity, 'guest_link');
        $link = $this->links->issue($identity, $request->fields, rtrim($this->context->baseUrl(), '/'));
        // What was opened, for how long and how much, never the address: it is the key.
        (new AuditLog($this->context->database))->audit(
            $identity->userId,
            'guest_link.create',
            $request->fields['target_kind'] === 'item' ? 'media_item' : (string) $request->fields['target_kind'],
            (string) $request->fields['target_id'],
            ['days' => $request->fields['days'] ?? null, 'max_downloads' => $link['max_downloads']]
        );
        Response::json(201, ['link' => $link]);
    }

    /** @return array<string, mixed> */
    public function revoke(Request $request, Identity $identity): array
    {
        $revoked = $this->links->revoke($identity, $request->fields);
        $link = $request->fields['link_id'] ?? null;
        (new AuditLog($this->context->database))->audit($identity->userId, 'guest_link.revoke', 'guest_link', $link === null ? null : (string) $link);
        return $revoked;
    }

    /** @return array<string, mixed> */
    public function everybodys(Request $request, Identity $identity): array
    {
        return $this->links->everybodys($request->text('open', '1') === '1', $request->number('page', 1, 1, 10000), $request->number('limit', 25, 1, 100));
    }

    /** @return array<string, mixed> */
    public function close(Request $request, Identity $identity): array
    {
        $link = $request->id('link_id');
        $owner = $this->links->close($link);
        (new AuditLog($this->context->database))->audit($identity->userId, 'guest_link.revoke', 'guest_link', (string) $link, ['username' => $owner]);
        return ['success' => true];
    }
}
