"""Hand spot-check records (eyeballed against rendered PDF pages / page text) for parse_log_backfill.md.

Method: the parsed CSV rows at places 1, 2, 3, 10, a middle place and the last place were compared with the source. PDFs were
rendered to PNG with pypdfium2 and read by eye; Trackie inline pages were compared with the page text. 'img' = rendered page,
'text' = page text.
"""
SPOT = """| race | source | places checked | result |
|---|---|---|---|
| 2010-cis-...-M (Nationals) | img: 2010-cis-full-complete-results.pdf p1, p4 | 1 Boorsma 31:53, 2 Genest 32:07, 3 Wiebe 32:15, 10 Carr 33:03, 70 Thouin 35:10, 139 Le Toux 45:35 (140-141 DNF) | all match; 141 rows = 139 FIN + 2 DNF as printed |
| 2010-cis-...-F (Nationals) | img: same PDF p12, p15 | 1 Pearo 17:40, 2 Cliff 17:50, 3 Lalonde 18:14, 10 VanHie 18:51, 128 Leblanc-Laberge 24:59 (129-130 DNF) | all match |
| 2011-cis-...-M (Nationals) | text: Trackie page 1114 (tab table) | 1 Nixon 31:42.8, 2 Genest 31:48.6, 3 Walters 31:53.8, 10 Archer 32:36.6, 68 Miller 34:51.5, 134 Coallier 41:49.6 | all match; printed 'x/134' equals the row count |
| 2011-cis-...-F (Nationals) | text: same page | 1 Lalonde 18:00.4, 2 Jewett 18:07.9, 3 Pennock 18:14.2, 10 Secaffien 18:39.7, 69 Groves 20:06.4 (ties 68 Malette), 137 Le Vey 29:12.0 | all match |
| 2012-cis-...-M (Nationals) | img: 2012CISX-Country.pdf p1, p2, p4 | 1 Wiebe 30:21, 2 Proudfoot 31:05, 3 Hendrikx 31:09, 10 Cassidy 32:04, 66 McNeil 33:47 (team 'Z DALHOUSIE' as printed), 131 Browne 40:19 (132-134 DNF) | all match |
| 2012-cis-...-F (Nationals) | img: same PDF p11, p13 | 1 Seccafien 17:23, 2 Thompson 17:30, 3 Coates 17:31, 10 Corrick 17:47, 123 Merkel 24:56 | all match |
| 2013-cis-...-M (Nationals) | img: 2013-cis-xc-complete.pdf p10, p12 | 1 Hendrikx 30:49.3, 2 Woodfine 30:51.1, 3 Philibert-Thiboutot 31:01.8, 10 Sanders 31:52.8, 124 Caverson 38:27.3 | all match |
| 2013-cis-...-F (Nationals) | img: same PDF p1, p3 | 1 Staehli 20:51.4, 2 Thompson 21:08.8, 3 Coates 21:09.1, 10 Allison 22:00.4, 130 Rochette 28:18.4, 131 King DQ | all match |
| 2013-resq-...-M (RSEQ) | img: rseq_2013_131026-m.pdf p1-2 | 1 Philibert-Thiboutot 32:10.3, 2 Raymond 32:25.5, 3 Boisvert 32:26.7, 10 Labranche 33:57.4, 42 Coallier 37:04.6, 82 Fabre-Barthez 45:57.1 | all match (two different runners named Olivier Beland, places 31 and 41, are in the source) |
| 2010-rseq-...-F (RSEQ) | img: rseq_2010_101030-f.pdf p1-2 | 1 Mccuaig 18:12.0, 2 Roy 18:26, 3 Hughes 18:31, 10 Blouin 19:44, 29 Bernard-Brouillard 20:35, 57 Lafontaine 26:07 | all match (the last name is a man's first name in the women's list, as printed) |
| 2012-rseq-...-M (RSEQ) | img: Championnat_provincial_..._2012_resultats.pdf p1 | 1 Philibert-Thiboutot 32:37, 2 Raymond 32:39, 3 Noel-Hodge 32:43, 10 Menard 33:58, 36 Gervais-Robert 37:00, 70 Boudreault 55:10 | all match |
| 2012-oua-...-M (OUA) | img: Results-OUA2012-XC.pdf p1-2 | 1 Proudfoot 32:06.17, 2 Sikubwabo 32:22.74, 3 Nixon 32:23.16, 10 Archer 33:25.33, 48 Belluzzo 35:25.42, 95 Robinson 48:33.31 | all match (after stripping the lone 'R' grade token the shared Hy-Tek parser left on 'Sikubwabo') |
| 2013-oua-...-F (OUA) | img: 2013OUA-XC.pdf p1, p3 | 1 Coates 21:50.2, 2 Staehli 22:01.8, 3 Thompson 22:15.3, 10 Marton 22:51.0, 101 Steadman 32:06.9 | all match |
| 2011-aus-...-F (AUS) | img: 2011-10-29-AUS-champs.pdf p1 | 1 Van Gestel 17:47.1, 2 McIlroy 18:14.5, 3 Ryer 18:24.2, 10 Chappell 19:25.8, 28 Cameron 21:54.8, 54 Poirier 25:46.5, 55 Fowlie DNF | all match after two fixes found by this check ('DAL-R' rookie tag leaking into a name; DNF row dropped) |
| 2010-oua-...-M/F (OUA) | text: Trackie page 2271 | M 1 Genest 30:30.5 .. 97 Brennan 44:33.3 then 34 DNF; F 1 Pearo 17:00.4 .. 107 Farlow 25:14.1 | match (men's list and women's list use different column layouts; both read) |
| 2012-hargett-harrison-xc-M (OCR) | img: HargetteXC2012.pdf p1-2 | 1 Townshend 25:43.28, 2 Armstrong 25:59.03, 3 Blackney 26:04.53, 10 Neshkoff 26:32.75, 38 Modrak 28:48.93, 74 Curd 1:02:49.05 | all match |
| 2012-hargett-harrison-xc-F (OCR) | img: same PDF p3 | 1 Truelove 17:47.69, 2 Tallman 18:21.64, 3 Pieterson 18:28.53, 10 Cummings 19:05.06, 23 Rhodes 21:07.94, 45 Robinson 30:50.78 | all match; the printed 'DQ' row (Brown, Marygrove) is not captured |
| 2013-st-fx-...-F (OCR) | img: 2013_StFX_Invitational_Results.pdf p1 | 1 Mcilroy 21:58.11 (OCR reads the name 'Hcilroy'), 2 Hardy 22:20.53, 3 Chappell 22:44.31, 10 Reddy 24:01.06, 27 Hickey 26:10.18, 52 Deluca 36:31.15 | times, places and teams match; one OCR name error (Hcilroy); OCR names are not corrected |
"""
