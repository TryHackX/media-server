"""The queue an account leaves on one device and picks up on another, and the playlists it plays from."""
from __future__ import annotations

SETUP = r"""
$actions = new CatalogActions($db);
$me = identity($db, 'listener');
$save = static fn (string $device, bool $playing, array $more = []): ?string => $actions->savePlaybackQueue($me, $more + [
    'device_id' => $device, 'device_label' => $device, 'media_item_id' => TRACK, 'is_playing' => $playing, 'context' => 'Folder: Lista',
    'source' => ['kind' => 'directory', 'id' => 1, 'query' => '', 'shuffleMode' => 'off', 'shuffleSeed' => ''],
])['yielded_to'];
$claim = static fn (string $device, string $from): array =>
    $actions->claimPlaybackQueue($me, ['device_id' => $device, 'device_label' => $device, 'from_device_id' => $from])['queue'];
"""
PHONE, DESKTOP = "phone-000001", "desktop-000001"


def _listener(bridge_db, bridge_library, count: int = 3) -> int:
    bridge_library.scan("music", "music", [f"Lista/{number:03} - Utwór.mp3" for number in range(1, count + 1)])
    return bridge_db.user("listener")


def _run(bridge_php, bridge_db, body: str):
    track = bridge_db.item_id("Lista/001 - Utwór.mp3")
    return bridge_php.run((SETUP + body).replace("TRACK", str(track)).replace("PHONE", f"'{PHONE}'").replace("DESKTOP", f"'{DESKTOP}'"))


def test_taking_a_queue_over_stops_the_device_that_plays_and_only_that(bridge_db, bridge_library, bridge_php) -> None:
    _listener(bridge_db, bridge_library)
    result = _run(bridge_php, bridge_db, r"""
    $save(PHONE, false);
    $claim(DESKTOP, PHONE);
    $paused = $save(PHONE, true);
    $claim(DESKTOP, PHONE);
    // Another, silent tab of the same browser saves first: the mark is not for it.
    out(['paused' => $paused, 'silent_tab' => $save(PHONE, false), 'playing_tab' => $save(PHONE, true), 'once' => $save(PHONE, true)]);
    """)
    assert result == {"paused": None, "silent_tab": None, "playing_tab": DESKTOP, "once": None}


def test_a_device_that_comes_back_the_next_day_plays_on(bridge_db, bridge_library, bridge_php) -> None:
    _listener(bridge_db, bridge_library)
    assert _run(bridge_php, bridge_db, "$save(PHONE, true); $claim(DESKTOP, PHONE); $save(PHONE, false); out(true);") is True
    bridge_db.execute("UPDATE playback_queues SET yielded_at = DATE_SUB(yielded_at, INTERVAL 1 DAY) WHERE device_id = %s", (PHONE,))
    assert _run(bridge_php, bridge_db, "out($save(PHONE, true));") is None
    # The same for one that was still marked as playing when its tab closed hours ago.
    bridge_db.execute("UPDATE playback_queues SET updated_at = DATE_SUB(updated_at, INTERVAL 1 HOUR) WHERE device_id = %s", (PHONE,))
    assert _run(bridge_php, bridge_db, "$claim(DESKTOP, PHONE); out($save(PHONE, true));") is None


def test_what_a_queue_is_called_is_cut_to_size_and_never_refused(bridge_db, bridge_library, bridge_php) -> None:
    _listener(bridge_db, bridge_library)
    result = _run(bridge_php, bridge_db, r"""
    $save(PHONE, true, [
        'context' => str_repeat('Ж', 250), 'device_label' => str_repeat('ż', 80),
        'source' => ['kind' => 'directory', 'id' => 7, 'query' => "dwie\nlinie", 'shuffleMode' => 'off', 'shuffleSeed' => '',
                     'label' => str_repeat('ń', 300), 'sort' => 'rating_desc', 'filters' => ['format' => 'flac', 'decade' => '', 'obcy' => 'x']],
    ]);
    $row = $claim(DESKTOP, PHONE);
    out([mb_strlen($row['context']), mb_strlen($row['device_label']), mb_strlen($row['source']['label']), $row['source']['query'],
         $row['source']['sort'], $row['source']['filters']]);
    """)
    assert result == [191, 64, 255, "dwie linie", "rating_desc", {"format": "flac"}]


def test_a_playlist_is_opened_around_the_track_that_plays(bridge_db, bridge_library, bridge_php) -> None:
    listener = _listener(bridge_db, bridge_library, 250)
    playlist = bridge_db.insert("user_collections", user_id=listener, name="Długa", media_kind="music")
    bridge_db.execute(
        "INSERT INTO user_collection_items (collection_id, media_item_id, position)"
        " SELECT %s, id, ROW_NUMBER() OVER (ORDER BY relative_path DESC) FROM media_items WHERE media_kind = 'audio'",
        (playlist,),
    )
    track = bridge_db.item_id("Lista/050 - Utwór.mp3")
    result = _run(bridge_php, bridge_db, r"""
    $answer = [];
    foreach ([['position', ''], ['title_asc', ''], ['random', 'seed1234']] as [$sort, $seed]) {
        $page = static fn (?int $around, int $offset = 0): array => $actions->collectionPage($me, LISTA, 1, 100, $seed, $offset, $sort, $around);
        $all = [];
        for ($offset = 0; $offset < 250; $offset += 100) {
            $all = [...$all, ...array_column($page(null, $offset)['items'], 'id')];
        }
        $around = $page(KEPT);
        $answer[$sort] = [$around['offset'], array_column($around['items'], 'id') === array_slice($all, $around['offset'], 100),
                          in_array(KEPT, array_column($around['items'], 'id'), true), $page(999999)['offset']];
    }
    out($answer);
    """.replace("LISTA", str(playlist)).replace("KEPT", str(track)))
    # Track 50 of a list kept backwards stands at 201; the window ends where the list does.
    assert result["position"] == [150, True, True, 0]
    assert result["title_asc"] == [16, True, True, 0]
    assert result["random"][1:] == [True, True, 0]


def test_a_description_is_measured_in_letters(bridge_db, bridge_library, bridge_php) -> None:
    _listener(bridge_db, bridge_library)
    result = _run(bridge_php, bridge_db, r"""
    $create = static fn (string $name, string $description): array => attempt(static fn (): bool =>
        $actions->createCollection($me, ['name' => $name, 'description' => $description, 'media_kind' => 'music', 'rules' => null])['success']);
    out(['fits' => $create('Pierwsza', str_repeat('ż', 500)), 'too_long' => $create('Druga', str_repeat('ż', 501)),
         'one_letter' => $create('ż', ''), 'two_letters' => $create('żó', '')]);
    """)
    assert result["fits"] == {"ok": True, "value": True} and result["two_letters"]["ok"] is True
    assert result["too_long"]["message"] == "Tekst jest za długi (najwyżej 500 znaków)."
    assert result["one_letter"]["ok"] is False
