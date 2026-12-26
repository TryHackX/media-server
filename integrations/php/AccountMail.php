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
        'password' => [
            'pl' => ['Link do nowego hasła', "Cześć {name},\n\n"
                . "Aby ustawić nowe hasło w bibliotece TryHackX Media, otwórz poniższy link:\n\n{link}\n\n"
                . "Link jest ważny {minutes} minut i można go użyć jeden raz.\n"
                . "Jeżeli to nie Ty prosisz o nowe hasło, zignoruj tę wiadomość. Obecne hasło działa dalej.\n"],
            'en' => ['A link for a new password', "Hello {name},\n\n"
                . "To set a new password in the TryHackX Media library, open this link:\n\n{link}\n\n"
                . "The link works for {minutes} minutes and only once.\n"
                . "If it is not you who asked for a new password, ignore this message. Your present password still works.\n"],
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
        'server_trouble' => [
            'pl' => ['Serwer potrzebuje Twojej uwagi', "Cześć {name},\n\n"
                . "Od co najmniej dnia coś nie działa na serwerze TryHackX Media:\n\n{what}\n\n"
                . "Więcej jest w panelu, na zakładce Przegląd:\n\n{link}\n\n"
                . "O tej samej rzeczy nie napiszemy drugi raz. Dostaniesz jeszcze list, gdy wszystko wróci do normy.\n"],
            'en' => ['The server needs your attention', "Hello {name},\n\n"
                . "For a day or more something has not been working on the TryHackX Media server:\n\n{what}\n\n"
                . "The panel says more, under Overview:\n\n{link}\n\n"
                . "You will not be told of the same thing twice. One more letter comes when it is all right again.\n"],
        ],
        'server_well' => [
            'pl' => ['Serwer znowu działa jak trzeba', "Cześć {name},\n\nTo, o czym pisaliśmy, już działa:\n\n{what}\n\nPanel: {link}\n"],
            'en' => ['The server works as it should again', "Hello {name},\n\nWhat we wrote about works again:\n\n{what}\n\nThe panel: {link}\n"],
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

    /** What happened to an account, line by line; no letter about it has a link, for a link is what a forged one would have. */
    private const CHANGED = [
        'pl' => [
            'subject' => 'Zmiana na Twoim koncie',
            'text' => "Cześć {name},\n\nNa Twoim koncie w bibliotece TryHackX Media coś się zmieniło:\n\n{what}\n\nKiedy: {when}\nSkąd: {who}\n\n"
                . "Jeżeli to Ty albo ktoś, kogo o to prosisz, nic nie rób.\n"
                . "Jeżeli nie, wejdź na stronę tak jak zwykle, zmień hasło i w „Moje konto” wyloguj pozostałe urządzenia.\n"
                . "Gdy nie możesz się zalogować, od razu daj znać administratorowi serwera.\n\nW tym liście celowo nie ma żadnego linku.\n",
            'own' => 'z tego konta', 'other' => 'z panelu administratora',
            'password' => 'Hasło zostało zmienione.', 'address' => 'Adres e-mail został zmieniony.',
            'factor_on' => 'Weryfikacja dwuetapowa została włączona.', 'factor_off' => 'Weryfikacja dwuetapowa została wyłączona.',
            'admin_now' => 'Konto dostało prawa administratora.', 'super_admin_now' => 'Konto dostało prawa superadministratora.',
            'only_user' => 'Konto nie ma już praw administratora.', 'only_admin' => 'Konto nie ma już praw superadministratora, tylko administratora.',
        ],
        'en' => [
            'subject' => 'A change of your account',
            'text' => "Hello {name},\n\nSomething has changed in your account in the TryHackX Media library:\n\n{what}\n\nWhen: {when}\nFrom: {who}\n\n"
                . "If it was you, or somebody you asked, do nothing.\n"
                . "If not, open the site the way you always do, change the password, and under \"My account\" sign the other devices out.\n"
                . "If you cannot sign in, tell the administrator of the server at once.\n\nThere is no link in this letter, on purpose.\n",
            'own' => 'this account', 'other' => 'the administrator\'s panel',
            'password' => 'The password has been changed.', 'address' => 'The e-mail address has been changed.',
            'factor_on' => 'Two-step verification has been switched on.', 'factor_off' => 'Two-step verification has been switched off.',
            'admin_now' => 'The account has been given an administrator\'s rights.', 'super_admin_now' => 'The account has been given a super administrator\'s rights.',
            'only_user' => 'The account no longer has an administrator\'s rights.', 'only_admin' => 'The account no longer has a super administrator\'s rights, only an administrator\'s.',
        ],
    ];

    /**
     * @param list<string> $what keys of CHANGED
     * @param bool $own whether it was done from the account itself
     * @return array{0:string,1:string} subject and text
     */
    public static function accountChanged(string $language, string $username, array $what, bool $own, string $when): array
    {
        $words = self::CHANGED[$language];
        return [$words['subject'], self::filled($words['text'], [
            'name' => $username, 'when' => $when, 'who' => $words[$own ? 'own' : 'other'],
            'what' => implode("\n", array_map(static fn (string $one): string => '  · ' . $words[$one], $what)),
        ])];
    }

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
     * @param array<string, string|int> $values what stands for `{name}`, `{link}`, `{hours}` and `{minutes}`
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
