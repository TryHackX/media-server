<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** The library: looking through it, playing from it, and what an account or an administrator writes about its files. */
final class LibraryActions
{
    private readonly Access $access;

    public function __construct(private readonly Context $context)
    {
        $this->access = new Access($context->database);
    }

    /** @return array<string, mixed> */
    public function browse(Request $request, Identity $identity): array
    {
        $kind = $this->kind($request, $identity);
        return ['library' => (new LibraryBrowser($this->context->database))->browse(
            $identity,
            $kind,
            $request->optionalId('directory_id'),
            $request->text('query', ''),
            $request->number('page', 1, 1, 10000),
            $request->number('limit', 48, 1, 100),
            $request->text('sort', 'title_asc'),
            $request->text('random_seed', ''),
            $request->libraryFilters()
        )];
    }

    /** @return array<string, mixed> */
    public function item(Request $request, Identity $identity): array
    {
        return (new LibraryBrowser($this->context->database))->card($identity, $this->kind($request, $identity), $request->id('id'));
    }

    /** @return array<string, mixed> */
    public function filters(Request $request, Identity $identity): array
    {
        return ['filters' => (new LibraryFilters($this->context->database))->filterOptions($this->kind($request, $identity))];
    }

    /** @return array<string, mixed> */
    public function queue(Request $request, Identity $identity): array
    {
        $kind = $this->kind($request, $identity);
        return ['queue' => (new PlayQueue($this->context->database))->queue(
            $identity,
            $kind,
            $request->id('directory_id'),
            $request->number('offset', 0, 0, 1000000),
            $request->number('limit', 160, 1, 1000),
            $request->optionalId('around'),
            $request->text('query', ''),
            $request->libraryFilters(),
            $request->text('sort', 'path_asc'),
            $request->text('shuffle_mode', 'off'),
            $request->text('shuffle_seed', '')
        )];
    }

    /** @return array<string, mixed> */
    public function upNext(Request $request, Identity $identity): array
    {
        $this->access->assertLibraryAccess($identity, 'movies');
        return ['up_next' => (new NextUp($this->context->database))->upNext($identity, $request->id('media_item_id'), $request->number('limit', 8, 1, 24))];
    }

    /**
     * The whole start page in one answer; `shelf` asks for one shelf of it, `seed` for another roll of "surprise me".
     *
     * @return array<string, mixed>
     */
    public function home(Request $request, Identity $identity): array
    {
        $shelves = new HomeShelves($this->context->database, $identity, $this->access->accessibleLibraries($identity));
        return ['home' => $shelves->page(
            $request->number('limit', HomeShelves::DEFAULT_LIMIT, PHP_INT_MIN, PHP_INT_MAX),
            $request->optionalText('shelf'),
            $request->optionalText('seed')
        )];
    }

    /** @return array<string, mixed> */
    public function declineSuggestion(Request $request, Identity $identity): array
    {
        return (new HomeDismissals($this->context->database, $identity, $this->access->accessibleLibraries($identity)))->dismiss($request->fields);
    }

    /** @return array<string, mixed> */
    public function leaveUnfinished(Request $request, Identity $identity): array
    {
        return $this->playback()->dismissContinue($identity, $request->fields);
    }

    public function preview(Request $request, Identity $identity): never
    {
        $itemId = $request->id('media_item_id');
        $own = (new ArtworkAndTags($this->context->database))->artwork($identity, $itemId);
        if ($own !== null) {
            Response::image($own['mime_type'], $own['image_data']);
        }
        $small = $request->text('small', '') === '1';
        Response::redirect($this->context->transfers()->thumbnail($identity, $itemId, $small), CatalogTransferGateway::THUMBNAIL_REDIRECT_SECONDS);
    }

    /** @return array<string, mixed> */
    public function rate(Request $request, Identity $identity): array
    {
        return ['rating' => $this->playback()->rate($identity, $request->fields)];
    }

    /** @return array<string, mixed> */
    public function played(Request $request, Identity $identity): array
    {
        return $this->playback()->playback($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function love(Request $request, Identity $identity): array
    {
        return $this->playback()->setFavorites($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function chooseTracks(Request $request, Identity $identity): array
    {
        return $this->playback()->chooseTracks($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function shiftSubtitles(Request $request, Identity $identity): array
    {
        $itemId = $request->id('media_item_id');
        $this->access->assertItem($identity, $itemId, 'video');
        (new SubtitleShifts($this->context->database))->save($identity, $itemId, $request->fields);
        return ['success' => true];
    }

    /** @return array<string, mixed> */
    public function correct(Request $request, Identity $identity): array
    {
        return (new ArtworkAndTags($this->context->database))->correctMany($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function describe(Request $request, Identity $identity): array
    {
        return (new ArtworkAndTags($this->context->database))->saveMetadata($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function cover(Request $request, Identity $identity): array
    {
        return (new ArtworkAndTags($this->context->database))->saveArtwork($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function devices(Request $request, Identity $identity): array
    {
        return ['devices' => $this->queues()->playbackQueues($identity, $request->text('device_id', ''), $this->context->sessions->idleSeconds)];
    }

    /** @return array<string, mixed> */
    public function saveDevice(Request $request, Identity $identity): array
    {
        // By the session that saves it the list of devices follows a sign-out.
        return $this->queues()->savePlaybackQueue($identity, $request->fields, $this->context->sessionPrint());
    }

    /** @return array<string, mixed> */
    public function forgetDevice(Request $request, Identity $identity): array
    {
        return $this->queues()->forgetPlaybackQueue($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function takeOverDevice(Request $request, Identity $identity): array
    {
        return $this->queues()->claimPlaybackQueue($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function starredPresets(Request $request, Identity $identity): array
    {
        return (new Visualizers($this->context->database))->visualizerFavorites($identity);
    }

    /** @return array<string, mixed> */
    public function starPresets(Request $request, Identity $identity): array
    {
        return (new Visualizers($this->context->database))->saveVisualizerFavorites($identity, $request->fields);
    }

    private function kind(Request $request, Identity $identity): string
    {
        $kind = $request->text('kind', '');
        $this->access->assertLibraryAccess($identity, $kind);
        return $kind;
    }

    private function playback(): PlaybackActions
    {
        return new PlaybackActions($this->context->database);
    }

    private function queues(): PlaybackQueues
    {
        return new PlaybackQueues($this->context->database);
    }
}
