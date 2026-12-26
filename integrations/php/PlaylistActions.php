<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** Playlists, and lists and ratings brought from elsewhere or taken there. */
final class PlaylistActions
{
    private readonly Collections $collections;
    private readonly PlaylistImporter $importer;

    public function __construct(private readonly Context $context)
    {
        $this->collections = new Collections($context->database);
        $this->importer = new PlaylistImporter($context->database);
    }

    /** @return array<string, mixed> */
    public function all(Request $request, Identity $identity): array
    {
        return ['collections' => $this->collections->collections(
            $identity,
            $request->optionalText('kind'),
            $request->text('owner', 'mine'),
            $request->text('visibility', 'all'),
            true,
            $request->text('sort', 'updated_desc'),
            namesOnly: $request->text('names', '') === '1'
        )];
    }

    /** @return array<string, mixed> */
    public function page(Request $request, Identity $identity): array
    {
        return ['collection' => $this->collections->collectionPage(
            $identity,
            $request->id('collection_id'),
            $request->number('page', 1, 1, 10000),
            $request->number('limit', 100, 1, 100),
            $request->text('shuffle_seed', ''),
            $request->number('offset', 0, 0, 1000000),
            $request->text('sort', 'position'),
            $request->optionalId('around')
        )];
    }

    /** The cover of its own; without one the card draws the covers of what is on the list. */
    public function preview(Request $request, Identity $identity): never
    {
        $cover = $this->collections->collectionArtwork($identity, $request->id('collection_id'));
        if ($cover === null) {
            Response::json(404, ['error' => 'artwork_not_found']);
        }
        Response::image($cover['mime_type'], $cover['image_data']);
    }

    /** @return array<string, mixed> */
    public function count(Request $request, Identity $identity): array
    {
        return $this->collections->countByRules($identity, $request->fields);
    }

    public function create(Request $request, Identity $identity): never
    {
        Response::json(201, $this->collections->createCollection($identity, $request->fields));
    }

    /** @return array<string, mixed> */
    public function update(Request $request, Identity $identity): array
    {
        return $this->collections->updateCollection($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function delete(Request $request, Identity $identity): array
    {
        return $this->collections->deleteCollection($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function share(Request $request, Identity $identity): array
    {
        return $this->collections->setCollectionShared($identity, $request->fields);
    }

    /**
     * Files by their numbers, or a whole folder of a library.
     *
     * @return array<string, mixed>
     */
    public function putItems(Request $request, Identity $identity): array
    {
        $fields = $request->fields;
        $directory = $request->optionalId('directory_id');
        if ($directory !== null) {
            $kind = $request->text('kind');
            (new Access($this->context->database))->assertLibraryAccess($identity, $kind);
            $fields['media_item_ids'] = (new LibraryFolders($this->context->database))->folderItemIds($kind, $directory, Input::MOST_AT_ONCE + 1);
            if ($fields['media_item_ids'] === [] || count($fields['media_item_ids']) > Input::MOST_AT_ONCE) {
                throw new BridgeRequestException('Folder jest pusty albo ma więcej niż 1000 plików.');
            }
        }
        return $this->collections->setCollectionItems($identity, $fields);
    }

    /** @return array<string, mixed> */
    public function moveItem(Request $request, Identity $identity): array
    {
        return $this->collections->moveCollectionItem($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function rate(Request $request, Identity $identity): array
    {
        return ['rating' => $this->collections->rateCollection($identity, $request->fields)];
    }

    /** @return array<string, mixed> */
    public function cover(Request $request, Identity $identity): array
    {
        return $this->collections->saveCollectionArtwork($identity, $request->fields);
    }

    public function export(Request $request, Identity $identity): never
    {
        Response::download((new CollectionExport($this->context->database))
            ->exportCollection($identity, $request->id('collection_id'), $request->text('format', 'm3u')));
    }

    public function exportRatings(Request $request, Identity $identity): never
    {
        Response::download((new CollectionExport($this->context->database))
            ->exportRatings($identity, $request->text('format', 'csv'), $request->text('separator', 'comma')));
    }

    /** @return array<string, mixed> */
    public function imports(Request $request, Identity $identity): array
    {
        $import = $request->optionalId('import_id');
        return ['imports' => $import === null
            ? ['pending' => $this->importer->pending($identity), 'max_bytes' => PlaylistParser::MAX_BYTES]
            : $this->importer->status($identity, $import)];
    }

    /**
     * The file arrives gzipped and base64-encoded inside the JSON body, like everything else the bridge is sent.
     *
     * @return array<string, mixed>
     */
    public function startImport(Request $request, Identity $identity): array
    {
        $document = base64_decode($request->text('content', ''), true);
        if ($document !== false && $request->flag('packed')) {
            $document = @gzdecode($document, PlaylistParser::MAX_BYTES + 1);
        }
        if ($document === false) {
            throw new BridgeRequestException('Nie udało się odczytać przesłanego pliku.');
        }
        return ['import' => $this->importer->start($identity, $document, $request->text('source_name', 'playlist'), $request->text('media_kind', 'music'))];
    }

    /** @return array<string, mixed> */
    public function resolveImport(Request $request, Identity $identity): array
    {
        return $this->importer->resolve($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function applyImport(Request $request, Identity $identity): array
    {
        return $this->importer->apply($identity, $request->id('import_id'), $request->fields);
    }

    /** @return array<string, mixed> */
    public function discardImport(Request $request, Identity $identity): array
    {
        return $this->importer->discard($identity, $request->id('import_id'));
    }
}
