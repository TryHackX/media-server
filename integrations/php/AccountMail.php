<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** The words of every letter the server sends, in the language of whoever gets it. */
final class AccountMail
{
    private const LETTERS = [
        'activation' => [
            'pl' => ['Potwierdź swoje konto', "Cześć {name},\n\n"
                . "Aby dokończyć zakładanie konta w bibliotece TryHackX Media, otwórz poniższy link:\n\n{link}\n\n"
                . "Link jest ważny {hours} godziny i można go użyć jeden raz.\n"
                . "Jeżeli to nie Ty zakładasz konto, zignoruj tę wiadomość. Bez kliknięcia nic się nie stanie.\n"],
            'en' => ['Confirm your account', "Hello {name},\n\n"
                . "To finish making an account in the TryHackX Media library, open this link:\n\n{link}\n\n"
                . "The link works for {hours} hours and only once.\n"
                . "If it is not you who is making the account, ignore this message. Nothing happens without the click.\n"],
        ],
        'name_taken' => [
            'pl' => ['Ta nazwa użytkownika jest zajęta', "Cześć,\n\n"
                . "Ktoś (zapewne Ty) próbował założyć konto „{name}” w bibliotece TryHackX Media z tym adresem e-mail.\n"
                . "Ta nazwa jest już zajęta, więc konto nie powstało. Wybierz inną nazwę i spróbuj ponownie:\n\n{link}\n\n"
                . "Jeżeli to nie Ty, zignoruj tę wiadomość. Nic się nie stało.\n"],
            'en' => ['This username is taken', "Hello,\n\n"
                . "Somebody (probably you) tried to make an account called \"{name}\" in the TryHackX Media library with this e-mail address.\n"
                . "The name is taken, so there is no account. Choose another name and try again:\n\n{link}\n\n"
                . "If it was not you, ignore this message. Nothing has happened.\n"],
        ],
        'has_account' => [
            'pl' => ['Ten adres ma już konto', "Cześć {name},\n\n"
                . "Ktoś próbował założyć nowe konto w bibliotece TryHackX Media z tym adresem e-mail,\n"
                . "ale ten adres należy już do Twojego konta, więc nic nie zostało założone. Zalogować się możesz tutaj:\n\n{link}\n\n"
                . "Jeżeli to nie Ty, zignoruj tę wiadomość. Twoje konto pozostaje bez zmian.\n"],
            'en' => ['This address has an account already', "Hello {name},\n\n"
                . "Somebody tried to make a new account in the TryHackX Media library with this e-mail address,\n"
                . "but the address belongs to your account, so nothing was made. You can sign in here:\n\n{link}\n\n"
                . "If it was not you, ignore this message. Your account stays as it is.\n"],
        ],
        'waiting' => [
            'pl' => ['Konto czeka na potwierdzenie', "Cześć,\n\n"
                . "Z tym adresem e-mail założono już konto „{name}” w bibliotece TryHackX Media i czeka ono na potwierdzenie.\n"
                . "Otwórz link z poprzedniej wiadomości albo poproś o nowy na stronie logowania („Nie dotarł link aktywacyjny?”):\n\n{link}\n\n"
                . "Jeżeli to nie Twoje konto, nic nie rób. Niepotwierdzone zniknie samo, a wtedy założysz własne.\n"],
            'en' => ['An account is waiting to be confirmed', "Hello,\n\n"
                . "An account called \"{name}\" was made in the TryHackX Media library with this e-mail address, and it is waiting to be confirmed.\n"
                . "Open the link in the message before this one, or ask for a new one on the sign-in page (\"No activation link?\"):\n\n{link}\n\n"
                . "If the account is not yours, do nothing. Left unconfirmed it goes away by itself, and then you can make your own.\n"],
        ],
        'address_of_another' => [
            'pl' => ['Ten adres ma już konto', "Cześć {name},\n\n"
                . "Ktoś chciał podpiąć ten adres e-mail do innego konta w bibliotece TryHackX Media,\n"
                . "ale należy on już do Twojego konta, więc nic się nie zmieniło.\n\n"
                . "Jeżeli to Ty, zaloguj się na to konto albo najpierw zmień w nim adres.\n"
                . "Jeżeli to nie Ty, zignoruj tę wiadomość.\n"],
            'en' => ['This address has an account already', "Hello {name},\n\n"
                . "Somebody wanted to give this e-mail address to another account in the TryHackX Media library,\n"
                . "but it belongs to your account, so nothing has changed.\n\n"
                . "If it was you, sign in to that account, or change the address in it first.\n"
                . "If it was not you, ignore this message.\n"],
        ],
        'address_change' => [
            'pl' => ['Potwierdź nowy adres e-mail', "Cześć {name},\n\n"
                . "Aby potwierdzić zmianę adresu e-mail w bibliotece TryHackX Media, otwórz poniższy link:\n\n{link}\n\n"
                . "Link jest ważny {hours} godziny i można go użyć jeden raz.\n"
                . "Jeżeli to nie Ty prosisz o zmianę, zignoruj tę wiadomość. Adres pozostanie bez zmian.\n"],
            'en' => ['Confirm the new e-mail address', "Hello {name},\n\n"
                . "To confirm the change of your e-mail address in the TryHackX Media library, open this link:\n\n{link}\n\n"
                . "The link works for {hours} hours and only once.\n"
                . "If it is not you who asked for the change, ignore this message. The address stays as it is.\n"],
        ],
        'address_change_notice' => [
            'pl' => ['Prośba o zmianę adresu e-mail', "Cześć {name},\n\n"
                . "Na Twoim koncie w bibliotece TryHackX Media poproszono o zmianę adresu e-mail.\n"
                . "Nowy adres zacznie obowiązywać dopiero po kliknięciu linku wysłanego na ten nowy adres.\n\n"
                . "Jeżeli to Ty, nic więcej nie trzeba robić.\n"
                . "Jeżeli to nie Ty, zmień hasło w zakładce „Moje konto” i zamknij pozostałe sesje:\n"
                . "ktoś zna Twoje obecne hasło.\n"],
            'en' => ['A change of your e-mail address was asked for', "Hello {name},\n\n"
                . "Somebody signed in to your account in the TryHackX Media library asked to change its e-mail address.\n"
                . "The new address counts only once the link sent to it has been opened.\n\n"
                . "If it was you, there is nothing more to do.\n"
                . "If it was not you, change your password in \"My account\" and close the other sessions:\n"
                . "somebody knows your present password.\n"],
        ],
    ];

    private const DIGEST = [
        'pl' => ['subject' => 'Nowości w bibliotece TryHackX Media', 'hello' => 'Cześć {name},',
            'one' => 'W bibliotece pojawiła się {count} nowa pozycja:', 'few' => 'W bibliotece pojawiły się {count} nowe pozycje:',
            'many' => 'W bibliotece pojawiło się {count} nowych pozycji:', 'music' => 'Muzyka', 'movies' => 'Filmy', 'more' => 'i {count} więcej',
            'whole' => 'Cała biblioteka: {link}',
            'why' => "Ten przegląd wysyłamy raz w tygodniu, bo tak ustawiono to na koncie.\nMożna go wyłączyć w zakładce „Moje konto”."],
        'en' => ['subject' => 'New in the TryHackX Media library', 'hello' => 'Hello {name},',
            'one' => '{count} new item in the library:', 'few' => '{count} new items in the library:',
            'many' => '{count} new items in the library:', 'music' => 'Music', 'movies' => 'Films', 'more' => 'and {count} more',
            'whole' => 'The whole library: {link}',
            'why' => "This summary is sent once a week, because the account asks for it.\nIt can be switched off in \"My account\"."],
    ];

    /** The language a letter is written in, of a value from a request or from an account's preferences. */
    public static function language(mixed $wanted): string
    {
        return $wanted === 'en' ? 'en' : 'pl';
    }

    public static function languageOf(mixed $preferencesJson): string
    {
        $stored = is_string($preferencesJson) ? json_decode($preferencesJson, true) : null;
        return self::language(is_array($stored) ? ($stored['language'] ?? null) : null);
    }

    /**
     * @param array<string, string|int> $values what stands for `{name}`, `{link}` and `{hours}`
     * @return array{0:string,1:string} subject and text
     */
    public static function letter(string $which, string $language, array $values): array
    {
        [$subject, $text] = self::LETTERS[$which][$language];
        return [$subject, self::filled($text, $values)];
    }

    /**
     * @param array{total:int,libraries:array<int, array{kind:string,count:int,titles:array<int,string>}>} $news
     * @return array{0:string,1:string} subject and text
     */
    public static function digest(string $language, string $username, array $news, string $link): array
    {
        $words = self::DIGEST[$language];
        $lines = [self::filled($words['hello'], ['name' => $username]), '', self::filled($words[self::form($news['total'])], ['count' => $news['total']]), ''];
        foreach ($news['libraries'] as $library) {
            $lines[] = "{$words[$library['kind']]} ({$library['count']}):";
            foreach ($library['titles'] as $title) {
                $lines[] = '  · ' . $title;
            }
            $more = $library['count'] - count($library['titles']);
            if ($more > 0) {
                $lines[] = '  … ' . self::filled($words['more'], ['count' => $more]);
            }
            $lines[] = '';
        }
        array_push($lines, self::filled($words['whole'], ['link' => $link]), '', $words['why']);
        return [$words['subject'], implode("\n", $lines) . "\n"];
    }

    /** 1 nowa, 2 nowe, 5 nowych, 12 nowych, 22 nowe. */
    private static function form(int $count): string
    {
        if ($count === 1) {
            return 'one';
        }
        return $count % 10 >= 2 && $count % 10 <= 4 && ($count % 100 < 12 || $count % 100 > 14) ? 'few' : 'many';
    }

    /** @param array<string, string|int> $values */
    private static function filled(string $text, array $values): string
    {
        return strtr($text, array_combine(array_map(static fn (string $name): string => "{{$name}}", array_keys($values)), array_map(strval(...), $values)));
    }
}
