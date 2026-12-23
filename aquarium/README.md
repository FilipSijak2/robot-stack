# Nadzor akvarija

Web stranica za mobitel sa slikom RealSense kamere uživo i prepoznavanjem crvenog borca.
Robot stack i akvarij ne mogu istovremeno koristiti kameru, pa se između njih prebacuje:

```bash
scripts/aquarium_mode.sh on      # ugasi robota, upali akvarij, ispiši adresu
scripts/aquarium_mode.sh status
scripts/aquarium_mode.sh off     # ugasi akvarij, vrati robota
```

`on` radi `docker compose down` za robot stack. Nemoj umjesto toga koristiti
`docker compose stop`: nakon nestanka struje robot bi se sam upalio i uzeo kameru.

## Pristup s mobitela

Instaliraj Tailscale na mobitel, prijavi se u isti tailnet kao Raspberry i otvori
`http://<tailscale-ip>:8090`. Nemoj otvarati port na routeru.

Stranica je dostupna i na kućnoj mreži. Za lozinku postavi `AQUARIUM_PASSWORD` u `.env`
i ponovno pokreni `on`; korisničko ime može biti bilo što.

## Prije puta

- [ ] Na [login.tailscale.com](https://login.tailscale.com/admin/machines) isključi istek ključa za Raspberry (*Disable key expiry*).
- [ ] `sudo systemctl enable docker tailscaled`
- [ ] Učvrsti kameru okomito na staklo, bez odsjaja lampe i prozora.
- [ ] Stavi lampu akvarija na timer. U mraku se ništa ne vidi.
- [ ] Na stranici pod *Podešavanje prepoznavanja* označi akvarij i crvene stvari koje nisu riba.
- [ ] Na mobitelu ugasi Wi-Fi i provjeri da stranica radi preko mobilne mreže.
- [ ] Isključi i uključi struju Raspberryju i provjeri da se stranica sama vrati.

## Prepoznavanje

Traži crvene mrlje i daje prednost onima koje se miču. Boja se podešava u `.env`:

| Varijabla | Zadano | Kada mijenjati |
| --- | --- | --- |
| `FISH_SAT_MIN` | 110 | smanji (npr. 80) ako ne vidi borca, povećaj ako hvata druge stvari |
| `FISH_VAL_MIN` | 50 | smanji ako je borac tamnocrven ili je slaba rasvjeta |
| `FISH_HUE_LOW_MAX` | 10 | smanji ako hvata narančasto |
| `FISH_HUE_HIGH_MIN` | 165 | povećaj ako hvata ružičasto |

„Ne vidim borca” ne znači da nešto nije u redu: može biti iza biljke ili u skrovištu.

## Problemi

```bash
docker logs --tail 50 aquarium_cam
```

Kamera se nakon prekida sama ponovno spaja. Probni video umjesto kamere: `AQUARIUM_SOURCE=/putanja/u/kontejneru.mp4`.

Testovi: `pip install -r aquarium/requirements.txt pytest && pytest aquarium/tests`
