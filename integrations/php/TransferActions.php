<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** What the bridge gives an address for: a file to play or to keep, and archives. Rights are asked before anything is looked for. */
final class TransferActions
{
    private readonly CatalogTransferGateway $transfers;

    public function __construct(private readonly Context $context)
    {
        $this->transfers = $context->transfers();
    }

    /** @return array<string, mixed> */
    public function file(Request $request, Identity $identity): array
    {
        $itemId = $request->id('media_item_id');
        $inline = $request->flag('inline', true);
        if (!$inline) {
            // Playing is not downloading.
            $this->context->gate->admitAccount($identity, 'download');
        }
        $transfer = $this->transfers->file($identity, $itemId, $inline);
        if (!$inline || $transfer['media_kind'] !== 'video') {
            return ['transfer' => $transfer];
        }
        return [
            'transfer' => $transfer,
            'subtitles' => $this->transfers->subtitles($identity, $itemId),
            'tracks' => (new TrackChoices($this->context->database))->forItem($identity, $itemId),
            'shifts' => (new SubtitleShifts($this->context->database))->forItem($identity, $itemId),
        ];
    }

    /** @return array<string, mixed> */
    public function compatible(Request $request, Identity $identity): array
    {
        $itemId = $request->id('media_item_id');
        $this->context->gate->admitAccount($identity, 'compat');
        return [
            'transfer' => $this->transfers->stereo($identity, $itemId),
            'tracks' => (new TrackChoices($this->context->database))->forItem($identity, $itemId),
            'shifts' => (new SubtitleShifts($this->context->database))->forItem($identity, $itemId),
        ];
    }

    /** @return array<string, mixed> */
    public function chosen(Request $request, Identity $identity): array
    {
        $ids = $request->fields['media_item_ids'] ?? null;
        if (!is_array($ids)) {
            throw new BridgeRequestException();
        }
        return $this->pack($identity, 'selection', $request->text('download_name', 'media.zip'), static fn (): array => $ids);
    }

    /**
     * What a search found, which is as good as chosen by hand.
     *
     * @return array<string, mixed>
     */
    public function found(Request $request, Identity $identity): array
    {
        $kind = $this->kind($request, $identity);
        $directory = $request->id('directory_id');
        $filters = $request->fields['filters'] ?? [];
        if (!is_array($filters)) {
            throw new BridgeRequestException();
        }
        $filters = (new Request($request->action, $filters))->libraryFilters();
        $query = $request->text('query');
        return $this->pack($identity, 'selection', $request->text('download_name', 'wyniki-wyszukiwania.zip'), fn (): array => $this->selection()->archiveSearchItemIds($kind, $directory, $query, $filters));
    }

    /**
     * Taking the top folder is taking the library, which is a right of its own.
     *
     * @return array<string, mixed>
     */
    public function folder(Request $request, Identity $identity): array
    {
        $kind = $this->kind($request, $identity);
        $directory = $request->id('directory_id');
        return $this->pack($identity, (new LibraryFolders($this->context->database))->directoryScope($kind, $directory), $request->text('download_name', 'folder.zip'), fn (): array => $this->selection()->archiveItemIds($kind, $directory));
    }

    /** @return array<string, mixed> */
    public function playlist(Request $request, Identity $identity): array
    {
        $collection = $request->id('collection_id');
        return $this->pack($identity, 'folder', $request->text('download_name', 'playlista.zip'), fn (): array => (new Collections($this->context->database))->archiveCollectionItemIds($identity, $collection));
    }

    /**
     * @param callable(): list<int> $files
     * @return array<string, mixed>
     */
    private function pack(Identity $identity, string $scope, string $name, callable $files): array
    {
        $this->transfers->assertDownloadScope($identity, $scope);
        $this->context->gate->admitAccount($identity, 'download');
        return ['transfer' => $this->transfers->archive($identity, $files(), $name, $scope)];
    }

    private function kind(Request $request, Identity $identity): string
    {
        $kind = $request->text('kind');
        (new Access($this->context->database))->assertLibraryAccess($identity, $kind);
        return $kind;
    }

    private function selection(): ArchiveSelection
    {
        return new ArchiveSelection($this->context->database);
    }
}
