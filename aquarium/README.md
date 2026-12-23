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
- [ ] Uključi zaštitu od pregrijavanja: `sudo monitoring/rpi/scripts/thermal_guard.sh install`, pa isprobaj `sudo rpi-thermal-guard test` (odmah gasi Pi, treba se vratiti za 3 minute). Vidi [monitoring/README.md](../monitoring/README.md#overheating-protection).
- [ ] Učvrsti kameru okomito na staklo, bez odsjaja lampe i prozora.
- [ ] Stavi lampu akvarija na timer. U mraku se ništa ne vidi.
- [ ] Na stranici pod *Podešavanje prepoznavanja* nauči boju borca, označi akvarij i stvari koje nisu riba.
- [ ] Na mobitelu ugasi Wi-Fi i provjeri da stranica radi preko mobilne mreže.
- [ ] Isključi i uključi struju Raspberryju i provjeri da se stranica sama vrati.

## Slika

*Najbolja kvaliteta* šalje puni kadar senzora boje (1280x800 na D455) uz minimalnu kompresiju.
To na mobilnoj mreži može potrošiti više GB na sat; *Štedi podatke* šalje jednu sliku svake 3 sekunde.
Gumb u kutu slike otvara je preko cijelog zaslona. Zumira se s dva prsta ili dvostrukim dodirom. Zumirani dio stiže u punoj rezoluciji, a šum se
uklanja spajanjem zadnjih osam snimki. To ne stvara nove detalje: za njih približi kameru.

*Prikaži oznake* uključuje i isključuje okvire na slici. Vrijedi samo za taj uređaj, a prepoznavanje radi i dalje.

## Ekspozicija

*Automatski* mjeri svjetlo samo unutar označenog akvarija, pa ga prvo označi. Ako lampa i dalje
stvara bijele mrlje, prebaci na *Ručno* i smanji klizačem. Ručna vrijednost se ne prilagođava dobu dana.
Ekspozicija mijenja boje, zato nakon nje ponovno nauči boju borca.

## Metrike

`on` pokreće i Prometheus te Grafanu na `http://<tailscale-ip>:3001` (port: `AQUARIUM_GRAFANA_PORT`).
Grafana je samo za gledanje, bez prijave. Podaci se čuvaju 60 dana, najviše oko 1 GB.

Metrike Raspberryja daje `node_exporter` iz `monitoring/rpi`. Ako njih nema, a akvarij se vidi, provjeri
blokira li vatrozid promet iz Dockera prema portu 9100. Za status napajanja može trebati i
`rpi-robot-metrics.service`, vidi [monitoring/README.md](../monitoring/README.md).

Postojeća Grafana može prikazati isto: njezinom Prometheusu dodaj

```yaml
- job_name: aquarium
  static_configs:
    - targets: ["<pi-ip>:8090"]
```

i uvezi `monitoring/grafana/dashboards/aquarium.json` (*Dashboards > New > Import*).

## Prepoznavanje

Traži zbijene mrlje u boji borca. Nakon dodira drži se mjesta na kojem je borac, i kad miruje. Boju je najlakše naučiti dodirom:
*Nauči boju borca* zaustavi sliku, zatim dodirni borca. Naučena boja ima prednost pred `.env`,
a *Vrati zadanu crvenu* vraća ove vrijednosti:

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
