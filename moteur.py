# -*- coding: utf-8 -*-
"""
Moteur de match de rugby — v2.

Architecture validée point par point avec le propriétaire du projet :
- axe de terrain 0-100 (A attaque vers 100, B vers 0), possession,
  situation (open / scrum / lineout) et compteur de phases ;
- horloge flottante par phase (~0,55 min), mi-temps à un arrêt de jeu ;
- seed dédié par match (Dice) : un match est 100 % reproductible ;
- set pieces (scrum / lineout) modélisés comme situations propres ;
- cartons conservés, pénalités hybrides (delta de niveau + discipline + cumul
  de phase), tactiques = poids de secteurs (avant / charnière / arrière) ;
- pas de set plays ; à développer plus tard : ballons de récupération.

API publique inchangée : simuler_match(effectifs_40, ...) et
simuler_match_joueurs(XV, ...) — Saison.py / SuperRugbyAmerica.py ne bougent pas.
"""

import math
import random
from dataclasses import dataclass, field


VALEUR_CALIBRE = {
    "World Class": 98,
    "International": 90,
    "National": 80,
    "Pro": 70,
    "Semi-Pro": 60,
    "Amateur": 50,
}


class Dice:
    """Source aléatoire seedée : un match = un Dice, rejouable à l'identique."""

    def __init__(self, seed):
        self.seed = seed
        self._rng = random.Random(seed)

    def chance(self, p):
        return self._rng.random() < max(0.0, min(1.0, p))

    def gaussian(self, mean, std):
        s = sum(self._rng.random() for _ in range(12))
        z = max(-3.0, min(3.0, s - 6.0))
        return mean + z * std

    def contest_prob(self, a, b, sensitivity=15.0):
        """Probabilité logistique (style Elo) que a bat b."""
        return 1.0 / (1.0 + 10.0 ** ((b - a) / sensitivity))

    def pick(self, items):
        return self._rng.choice(list(items))


@dataclass
class Cartons:
    jaunes: list = field(default_factory=list)
    rouge: bool = False
    fautes_consecutives: int = 0
    count_jaune: int = 0
    count_rouge: int = 0


@dataclass
class Stats:
    essais_a: int = 0
    essais_b: int = 0
    penalites_a: int = 0
    penalites_b: int = 0
    drops_a: int = 0
    drops_b: int = 0
    jaunes_a: int = 0
    jaunes_b: int = 0
    rouges_a: int = 0
    rouges_b: int = 0


@dataclass
class Match:
    nom_a: str
    nom_b: str
    forme_a: float
    forme_b: float
    temps: float = 0.0
    score_a: int = 0
    score_b: int = 0
    stats: Stats = field(default_factory=Stats)
    cartons_a: Cartons = field(default_factory=Cartons)
    cartons_b: Cartons = field(default_factory=Cartons)
    secteurs_a: dict = None
    secteurs_b: dict = None
    joueurs_a: list = None
    joueurs_b: list = None
    roles: dict = field(default_factory=lambda: {"a": {}, "b": {}})
    callback_renvoi: object = None  # callable(match, est_a) -> "court"|"mi"|"long" (joueur humain)
    journal: list = field(default_factory=list)
    # --- état v2 ---
    position: float = 50.0      # axe 0-100 ; A attaque vers 100, B vers 0
    possession: str = "a"       # "a" ou "b"
    situation: str = "open"     # "open" | "scrum" | "lineout"
    phase: int = 0               # phases jouées depuis la prise de possession
    owner_setpiece: str = "a"     # équipe qui a le ballon en mêlée / qui lance en touche
    dice: Dice = None
    mi_temps: int = 1
    mi_temps_affiche: bool = False
    # Fatigue par poste : énergie 0-100 des 15 postes par équipe (ordre = POSTES_TITULAIRES)
    energie: dict = field(default_factory=lambda: {"a": {i: 100.0 for i in range(15)},
                                                   "b": {i: 100.0 for i in range(15)}})
    seuils_fatigue_logues: dict = field(default_factory=lambda: {"a": set(), "b": set()})

    def log(self, message):
        self.journal.append(f"[{self.temps:.0f}'] {message}")

    def ajouter_points(self, equipe, points):
        if equipe == "a":
            self.score_a += points
        elif equipe == "b":
            self.score_b += points
        else:
            raise ValueError("Équipe inconnue")


def calculer_force_equipe(effectif_40):
    """
    effectif_40: dictionnaire { "Calibre": nombre_de_joueurs }
    Exemple: {"World Class": 2, "International": 5, ...}
    """
    liste_notes = []
    for calibre, quantite in effectif_40.items():
        liste_notes.extend([VALEUR_CALIBRE[calibre]] * quantite)

    liste_notes.sort(reverse=True)

    top_23 = liste_notes[:23]
    reservistes = liste_notes[23:]

    moyenne_top23 = sum(top_23) / len(top_23)
    moyenne_reservistes = sum(reservistes) / len(reservistes) if reservistes else 0

    force_base = (moyenne_top23) * 0.8 + (moyenne_reservistes) * 0.2
    return force_base


def choisir_action_penalite(ecart_score, temps, essais_att, essais_def, dice=None):
    """
    Détermine si l'équipe tente les 3 points ou va en pénaltouche selon le contexte du match.
    ecart_score = score_attaquant - score_defenseur
    """
    def tirage(p):
        return dice.chance(p) if dice is not None else random.random() < p

    if temps >= 70:
        if ecart_score <= -11:
            return "PENALTOUCHE"
        if -10 <= ecart_score <= -8:
            return "PENALITE"
        if -7 <= ecart_score <= -4:
            return "PENALTOUCHE"
        if -3 <= ecart_score <= 0:
            return "PENALITE"
        if 1 <= ecart_score <= 5:
            return "PENALITE"

    if temps >= 65 and (essais_att - essais_def) == 2 and ecart_score > 7:
        return "PENALTOUCHE"
    elif temps >= 50 and (essais_att - essais_def) == 2:
        if tirage(0.60):
            return "PENALTOUCHE"
    elif temps >= 50 and ecart_score >= -18:
        return "PENALTOUCHE"
    elif (essais_att - essais_def) == 2:
        if tirage(0.50):
            return "PENALTOUCHE"

    return "PENALITE" if tirage(0.75) else "PENALTOUCHE"


# Poids des secteurs selon le rôle attendu : avant = possession/pénalités,
# charnière = pied, arrière = marquage.
POIDS_POSSESSION = {"avant": 3, "charniere": 2, "arriere": 1}
POIDS_PENALITE = {"avant": 3, "charniere": 2, "arriere": 1}
POIDS_MARQUAGE = {"avant": 1, "charniere": 2, "arriere": 3}


def score_secteur(secteurs, poids):
    """Moyenne pondérée (0-100) des notes de secteurs selon les poids."""
    total = sum(poids.values())
    return sum(secteurs[k] * poids[k] for k in poids) / total


def initialiser_match(equipe_a_40, equipe_b_40, nom_a, nom_b, avantage_domicile=True,
                      avantage_demi=False, forme_a=None, forme_b=None,
                      secteurs_a=None, secteurs_b=None, joueurs_a=None, joueurs_b=None,
                      roles_a=None, roles_b=None, seed=None, callback_renvoi=None):
    bonus_dom = 6 if avantage_domicile else 0
    bonus_demi = 3 if avantage_demi else 0
    if forme_a is None:
        forme_a = calculer_force_equipe(equipe_a_40)
    if forme_b is None:
        forme_b = calculer_force_equipe(equipe_b_40)
    forme_a += bonus_dom + bonus_demi
    if seed is None:
        seed = random.randrange(1 << 31)
    return Match(nom_a=nom_a, nom_b=nom_b, forme_a=forme_a, forme_b=forme_b,
                 secteurs_a=secteurs_a, secteurs_b=secteurs_b,
                 joueurs_a=joueurs_a, joueurs_b=joueurs_b,
                 roles={"a": roles_a or {}, "b": roles_b or {}}, dice=Dice(seed),
                 callback_renvoi=callback_renvoi)


def maj_chrono_jaunes(match, cartons, nom, duree):
    if not cartons.jaunes:
        return
    cartons.jaunes = [max(0, t - duree) for t in cartons.jaunes]
    cartons.jaunes = [t for t in cartons.jaunes if t > 0]
    cartons.count_jaune = len(cartons.jaunes)
    if not cartons.jaunes and not cartons.rouge:
        match.log(f"{nom} est de nouveau au complet (Fin du carton jaune).")


def forme_effective(forme, cartons):
    malus = 0.05 * (cartons.count_jaune + cartons.count_rouge) ** 2
    return forme * (1 - malus)


# --- Fatigue par poste (style DOR) ---

def tick_equipe(match, est_a, dt):
    """Draine l'énergie des 15 postes d'une équipe pour une durée dt (minutes).
    Chemin XV : drain selon Tenacity (WorkRate) et Stamina du joueur du poste.
    Chemin effectifs-40 : drain neutre identique pour tous les postes."""
    joueurs = match.joueurs_a if est_a else match.joueurs_b
    energie = match.energie["a" if est_a else "b"]
    for i in range(15):
        if joueurs:
            notes = joueurs[i].notes
            drain = dt * (0.5 + notes["Tenacity"] / 100) * (1.2 - notes["Stamina"] / 200) * 0.5
        else:
            drain = dt * 0.125
        energie[i] = max(0.0, energie[i] - drain)


def fatigue_mult_equipe(match, est_a):
    """Multiplicateur 0.72 (épuisé) .. 1.0 (frais), moyenne des 15 postes de l'équipe."""
    energie = match.energie["a" if est_a else "b"]
    return sum(0.72 + 0.28 * e / 100 for e in energie.values()) / 15


def forme_equipe_effective(match, est_a):
    """Forme réelle d'une équipe : forme de base x malus cartons x fatigue."""
    forme = match.forme_a if est_a else match.forme_b
    cartons = match.cartons_a if est_a else match.cartons_b
    return forme_effective(forme, cartons) * fatigue_mult_equipe(match, est_a)


def log_fatigue(match, est_a):
    """Loggue les seuils de fatigue franchis (90/80/70 %) une seule fois chacun."""
    nom = match.nom_a if est_a else match.nom_b
    cle = "a" if est_a else "b"
    mult = fatigue_mult_equipe(match, est_a)
    for seuil in (0.90, 0.80, 0.70):
        if mult <= seuil and seuil not in match.seuils_fatigue_logues[cle]:
            match.seuils_fatigue_logues[cle].add(seuil)
            match.log(f"{nom} commence à manquer de jus ({int(mult*100)} % d'énergie).")


def attribuer_roles(joueurs):
    """Helper OPTIONNEL : suggère des rôles d'après les notes du XV.
    Jamais appelé automatiquement — le manager désigne lui-même les rôles
    via roles_a / roles_b."""
    return {
        "buteur": max(joueurs, key=lambda j: j.notes["Goal Kick"]),
        "capitaine": max(joueurs, key=lambda j: j.notes["Leadership"]),
    }


def role(match, est_a, nom_role):
    """Rôle désigné par le manager pour cette équipe (None si non désigné)."""
    return match.roles.get("a" if est_a else "b", {}).get(nom_role)


def sang_froid_weight(temps):
    """Poids du sang-froid (Composure) dans la note effective du buteur selon le
    temps : 0 avant 38 min, croissant jusqu'à 0.75 à 80 min (pression de fin
    de match). Le début de match ne dépend que du Goal Kick."""
    return min(0.75, max(0.0, temps * (temps - 38) / 4480))


def note_buteur_effective(match, est_a):
    """Note effective du buteur à l'instant t : (1-w)*Goal Kick + w*Composure."""
    b = role(match, est_a, "buteur")
    if not b:
        return None
    w = sang_froid_weight(match.temps)
    return (1 - w) * b.notes["Goal Kick"] + w * b.notes["Composure"]


def goal_prob(match, est_a, distance):
    """Probabilité de réussite d'un tir aux buts à `distance` mètres.
    Courbe logistique calibrée sur les données ouvertes (Quarrie & Hopkins 2015 :
    72 % global, ~95 % à 20 m, ~50 % vers 45-50 m). Le buteur désigné décale la
    courbe via sa note effective (Goal Kick au début, de plus en plus de
    Composure en fin de match)."""
    eff = note_buteur_effective(match, est_a)
    if eff is None:
        d50 = 45  # buteur moyen, chemin effectifs-40
    else:
        d50 = 45 + (eff - 70) * 0.45
    return 1.0 / (1.0 + math.exp((distance - d50) / 8.5))


def taux_transformation(match, est_a, distance=25):
    """Transformation : tir depuis ~15-40 m selon l'endroit de l'essai."""
    return min(0.97, goal_prob(match, est_a, distance))


def taux_penalite(match, est_a, distance=30):
    """Pénalité : tir depuis la marque + recul de pose (~7 m)."""
    return min(0.97, goal_prob(match, est_a, distance))


def discipline_equipe(match, est_a):
    """Note de discipline (0-100) : 58 = neutre pour le chemin effectifs-40 ;
    sinon 100 - Aggression moyenne de l'effectif (un pack agressif = moins discipliné)."""
    joueurs = match.joueurs_a if est_a else match.joueurs_b
    if not joueurs:
        return 58
    return 100 - sum(j.notes["Aggression"] for j in joueurs) / len(joueurs)


# Noms DOR -> attributs generateur.py (18 attributs en anglais)
TRAD_ATTRIBUT = {"Handling": "Skill", "WorkRate": "Tenacity"}


def moyenne_attribut(match, est_a, attribut):
    joueurs = match.joueurs_a if est_a else match.joueurs_b
    if not joueurs:
        return 60
    attr = TRAD_ATTRIBUT.get(attribut, attribut)
    return sum(j.notes[attr] for j in joueurs) / len(joueurs)


def ajouter_essai(match, est_a, message):
    buteur = role(match, est_a, "buteur")
    # Conversion : distance selon l'endroit où l'essai a été aplati (~15-40 m)
    dist_conv = max(15.0, min(45.0, match.dice.gaussian(25, 8)))
    if match.dice.chance(taux_transformation(match, est_a, dist_conv)):
        points = 7
        if buteur:
            message += f" — transformation réussie par le buteur ({buteur.poste})"
    else:
        points = 5
    if est_a:
        match.score_a += points
        match.stats.essais_a += 1
    else:
        match.score_b += points
        match.stats.essais_b += 1
    match.log(f"{message} ({match.score_a} - {match.score_b})")


def tenter_penalite(match, est_a, distance=None):
    nom_att = match.nom_a if est_a else match.nom_b
    buteur = role(match, est_a, "buteur")
    tireur = f" (buteur : {buteur.poste})" if buteur else ""
    if distance is None:
        distance = dist_to_goal(match, est_a) + 7  # recul de pose
    if match.dice.chance(taux_penalite(match, est_a, distance)):
        if est_a:
            match.score_a += 3
            match.stats.penalites_a += 1
        else:
            match.score_b += 3
            match.stats.penalites_b += 1
        match.log(f"Pénalité réussie par {nom_att}{tireur}. ({match.score_a} - {match.score_b})")
    else:
        match.log(f"Pénalité manquée par {nom_att}{tireur} ! ({match.score_a} - {match.score_b})")


def tenter_drop(match, est_a):
    """
    Tente un drop en jeu ouvert si le contexte de score l'incite.
    Retourne True si un drop a été tenté (et marqué, comme dans l'ancien système).
    """
    score_att = match.score_a if est_a else match.score_b
    score_def = match.score_b if est_a else match.score_a
    ecart_score = score_att - score_def

    if not (-3 <= ecart_score <= 7):
        return False

    nom_att = match.nom_a if est_a else match.nom_b
    dist = dist_to_goal(match, est_a) + 8
    if not match.dice.chance(goal_prob(match, est_a, dist)):
        match.log(f"DROP manqué par {nom_att} ! ({match.score_a} - {match.score_b})")
        return False
    if est_a:
        match.score_a += 3
        match.stats.drops_a += 1
    else:
        match.score_b += 3
        match.stats.drops_b += 1
    match.log(f"DROP claqué par {nom_att} ! ({match.score_a} - {match.score_b})")
    return True


def donner_carton_jaune(match, est_a):
    fautif = "b" if est_a else "a"
    cartons_def = match.cartons_b if est_a else match.cartons_a
    cartons_def.jaunes.append(10)
    cartons_def.count_jaune += 1
    nom_fautif = match.nom_b if est_a else match.nom_a
    if est_a:
        match.stats.jaunes_b += 1
    else:
        match.stats.jaunes_a += 1
    A = match.dice.chance(0.4)
    if A and match.dice.chance(0.5):
        match.log(f"🟨 CARTON JAUNE contre {nom_fautif} ! Antijeu.")
    else:
        match.log(f"🟨 CARTON JAUNE pour {nom_fautif} ! Faute de règlement.")
    resoudre_penalite(match, est_a)


def donner_carton_rouge(match, est_a):
    fautif = "b" if est_a else "a"
    cartons_def = match.cartons_b if est_a else match.cartons_a
    cartons_def.rouge = True
    cartons_def.count_rouge += 1
    nom_fautif = match.nom_b if est_a else match.nom_a
    if est_a:
        match.stats.rouges_b += 1
    else:
        match.stats.rouges_a += 1
    match.log(f"🟥 CARTON ROUGE pour {nom_fautif} ! Jeu dangereux.")
    resoudre_penalite(match, est_a)


def sanctionner_faute(match, est_a):
    cartons_def = match.cartons_b if est_a else match.cartons_a
    cartons_att = match.cartons_a if est_a else match.cartons_b
    nom_def = match.nom_b if est_a else match.nom_a
    cartons_att.fautes_consecutives = 0
    cartons_def.fautes_consecutives += 1

    if cartons_def.fautes_consecutives >= 3:
        cartons_def.jaunes.append(10)
        cartons_def.count_jaune += 1
        cartons_def.fautes_consecutives = 0
        if est_a:
            match.stats.jaunes_b += 1
        else:
            match.stats.jaunes_a += 1
        match.log(f"🟨 CARTON JAUNE contre {nom_def} pour accumulation de fautes !")

    resoudre_penalite(match, est_a)


# ------------------------------------------------------------------
#  Géométrie du terrain (axe 0-100)
# ------------------------------------------------------------------

def dist_to_goal(match, est_a):
    return 100 - match.position if est_a else match.position


def dist_from_own_line(match, est_a):
    return match.position if est_a else 100 - match.position


def avancer(match, est_a, metres):
    match.position += metres if est_a else -metres
    match.position = max(0.0, min(100.0, match.position))


def coup_d_envoi(match, est_a, type_renvoi=None):
    """Coup d'envoi : botté depuis le centre, puis réception résolue.
    type_renvoi : "court" (récupérer, visée ~62/38 m), "mi" (25/75 m),
    "long" (occupation, 15/85 m). Par défaut : heuristique selon les formes."""
    if type_renvoi is None and match.callback_renvoi is not None:
        type_renvoi = match.callback_renvoi(match, est_a)  # choix du joueur humain
    if type_renvoi not in CIBLES_RENVOI:
        type_renvoi = choisir_type_renvoi(match, est_a)    # sinon heuristique automatique
    match.position = 50.0
    match.situation = "open"
    match.phase = 0
    nom = match.nom_a if est_a else match.nom_b
    match.log(f"Coup d'envoi de {nom} ({type_renvoi}).")
    resoudre_reception(match, est_a, type_renvoi)


# Distance visée depuis le centre (50 m) selon le type de renvoi
CIBLES_RENVOI = {"court": 12, "mi": 25, "long": 35}


def choisir_type_renvoi(match, est_a):
    """Heuristique : le botteur tente de récupérer (court) s'il est nettement
    supérieur, mi-distance s'il est légèrement supérieur, sinon long."""
    f_bot = forme_equipe_effective(match, est_a)
    f_rec = forme_equipe_effective(match, not est_a)
    if f_bot - f_rec >= 8:
        return "court"
    if f_bot - f_rec >= 2:
        return "mi"
    return "long"


def moyenne_ailiers(match, est_a, attribut):
    """Moyenne d'un attribut sur les ailiers du XV (poste 'ailier')."""
    joueurs = match.joueurs_a if est_a else match.joueurs_b
    if not joueurs:
        return moyenne_attribut(match, est_a, attribut)
    ailiers = [j for j in joueurs if j.poste == "ailier"]
    if not ailiers:
        return moyenne_attribut(match, est_a, attribut)
    attr = TRAD_ATTRIBUT.get(attribut, attribut)
    return sum(j.notes[attr] for j in ailiers) / len(ailiers)


def resoudre_reception(match, botteur_a, type_renvoi):
    """Réception d'un coup d'envoi.

    1. Atterrissage = gaussienne autour de la cible du type de renvoi ; plus le
       buteur (role 'buteur') a un Goal Kick élevé, plus la distribution est étroite.
    2. Duel aérien si le ballon atterrit assez loin : le seuil dépend du Goal Kick
       du botteur (tir haut) et de la Speed des ailiers receveurs (ex. botteur et
       ailiers élites -> duel possible jusqu'à ~15/85 m).
    3. Résolution du duel : proba de récupération par le botteur selon la distance
       du duel et le Handling/Skill des ailiers du botteur vs ceux du receveur.
    4. Sinon ballon au sol : renvoi court -> le botteur peut tenter de récupérer ;
       sinon le receveur ramasse. Touche directe -> lineout à 50 m pour le receveur.
    """
    dice = match.dice
    recv_a = not botteur_a
    b = role(match, botteur_a, "buteur")
    gk = b.notes["Goal Kick"] if b else 60
    sens = 1 if botteur_a else -1  # le botteur A tire vers 100, le botteur B vers 0

    # 1. Atterrissage
    ecart_cible = CIBLES_RENVOI[type_renvoi]
    std = max(2.5, 12 - gk / 10)  # buteur doué = distribution étroite
    landing = max(0.0, min(100.0, 50 + sens * max(0.0, dice.gaussian(ecart_cible, std))))
    match.position = landing
    dist_duel = abs(landing - 50)

    nom_b = match.nom_a if botteur_a else match.nom_b
    nom_r = match.nom_b if botteur_a else match.nom_a

    # touche directe (atterrissage limite ou aléa)
    if landing <= 0.5 or landing >= 99.5 or dice.chance(0.05):
        match.situation = "lineout"
        match.owner_setpiece = "a" if recv_a else "b"
        match.position = 50.0
        match.phase = 0
        match.log(f"Coup d'envoi de {nom_b} ({type_renvoi}) sorti en touche : lineout pour {nom_r} à 50 m.")
        return

    # 2. Seuil de duel aérien : tir haut (GK) + ailiers rapides
    vitesse_recv = moyenne_ailiers(match, recv_a, "Speed")
    seuil_duel = 20 + (gk - 60) * 0.3 + (vitesse_recv - 60) * 0.2

    if dist_duel >= seuil_duel:
        # 3. Duel aérien : Skill + Positioning (se placer sous le ballon) des ailiers
        # des deux côtés, modulé par la distance du duel
        hk_bot = (moyenne_ailiers(match, botteur_a, "Skill") + moyenne_ailiers(match, botteur_a, "Positioning")) / 2
        hk_rec = (moyenne_ailiers(match, recv_a, "Skill") + moyenne_ailiers(match, recv_a, "Positioning")) / 2
        p_recup = dice.contest_prob(hk_bot + (dist_duel - seuil_duel) * 0.1, hk_rec, 12)
        if dice.chance(p_recup):
            match.possession = "a" if botteur_a else "b"
            match.log(f"Duel aérien gagné par {nom_b} sur son coup d'envoi {type_renvoi} (ligne des {landing:.0f} m) !")
        else:
            match.possession = "a" if recv_a else "b"
            match.log(f"Duel aérien perdu par {nom_b} : {nom_r} récupère à la ligne des {landing:.0f} m.")
    else:
        # 4. Ballon au sol
        if type_renvoi == "court" and dice.chance(0.45):
            match.possession = "a" if botteur_a else "b"
            match.log(f"{nom_b} récupère son renvoi court au sol (ligne des {landing:.0f} m) !")
        else:
            match.possession = "a" if recv_a else "b"
            match.log(f"{nom_r} ramasse le coup d'envoi {type_renvoi} de {nom_b} (ligne des {landing:.0f} m).")
    match.situation = "open"
    match.phase = 0


def passer_en_touche(match, est_a_throw):
    """Ballon en touche : lineout pour l'équipe qui lance."""
    match.situation = "lineout"
    match.owner_setpiece = "a" if est_a_throw else "b"
    match.phase = 0


def passer_en_melee(match, est_a_feed):
    """Ballon à la mêlée : l'équipe qui introduit garde l'avantage."""
    match.situation = "scrum"
    match.owner_setpiece = "a" if est_a_feed else "b"
    match.phase = 0


# ------------------------------------------------------------------
#  Coups de pied : 3 intentions (pression / occupation / dégager)
# ------------------------------------------------------------------

def choisir_intention_coup_de_pied(match, est_a, from_own):
    if from_own <= 22 and match.dice.chance(0.6):
        return "degager"
    if from_own < 45:
        return "pression"
    return "occupation" if match.dice.chance(0.7) else "pression"


def resoudre_coup_de_pied(match, intention, est_a):
    dice = match.dice
    nom_att = match.nom_a if est_a else match.nom_b
    nom_def = match.nom_b if est_a else match.nom_a
    s_att = match.secteurs_a if est_a else match.secteurs_b
    boot = s_att["charniere"] if s_att and "charniere" in s_att else (match.forme_a if est_a else match.forme_b)
    reussite = min(0.95, 0.5 + boot / 200)
    adversaire = "b" if est_a else "a"

    if intention == "degager":
        # Uniquement dans ses propres 22 m : réussite = sortie en touche avec gain
        # de territoire selon les ratings ; manqué = relance adverse en open play.
        if dice.chance(reussite):
            gain = dice.gaussian(30, 6)
            avancer(match, est_a, gain)
            match.log(f"{nom_att} dégage en touche (ligne des {match.position:.0f} m).")
            passer_en_touche(match, not est_a)
        else:
            match.log(f"Coup de pied manqué par {nom_att} : relance pour {nom_def} !")
            match.possession = adversaire
            match.situation = "open"
            match.phase = 0
    elif intention == "occupation":
        # Réussite = gain de territoire selon les ratings, ballon contestable ;
        # manqué = touche directe pour l'adversaire à l'endroit du pied.
        if dice.chance(reussite):
            gain = dice.gaussian(25, 8)
            avancer(match, est_a, gain)
            match.log(f"Occupation de {nom_att} : ballon à la ligne des {match.position:.0f} m.")
            match.possession = adversaire
            match.situation = "open"
            match.phase = 0
        else:
            match.log(f"Coup de pied manqué par {nom_att} : touche directe pour {nom_def}.")
            passer_en_touche(match, not est_a)
    else:  # pression
        # Réussi = duel aérien (gagné : open/mêlée pour le boteur ; perdu : pour
        # l'adversaire) ; manqué = touche directe pour l'adversaire.
        if dice.chance(reussite):
            gain = dice.gaussian(34, 7)
            avancer(match, est_a, gain)
            p_duel = dice.contest_prob(forme_equipe_effective(match, est_a),
                                       forme_equipe_effective(match, not est_a), 16)
            if dice.chance(p_duel):
                match.log(f"Duel aérien gagné par {nom_att} après son coup de pied de pression.")
                if dice.chance(0.25):
                    passer_en_melee(match, est_a)
                else:
                    match.situation = "open"
                    match.phase = 0
            else:
                match.log(f"Duel aérien perdu par {nom_att} : ballon pour {nom_def}.")
                match.possession = adversaire
                if dice.chance(0.25):
                    passer_en_melee(match, not est_a)
                else:
                    match.situation = "open"
                    match.phase = 0
        else:
            match.log(f"Coup de pied de pression manqué par {nom_att} : touche directe pour {nom_def}.")
            passer_en_touche(match, not est_a)


# ------------------------------------------------------------------
#  Résolution d'une pénalité sifflée
# ------------------------------------------------------------------

def resoudre_penalite(match, est_a):
    """Logique actuelle conservée : tir au pied (3 pts) ou pénaltouche (lineout)."""
    s = match.stats
    essais_att = s.essais_a if est_a else s.essais_b
    essais_def = s.essais_b if est_a else s.essais_a
    score_att = match.score_a if est_a else match.score_b
    score_def = match.score_b if est_a else match.score_a
    action = choisir_action_penalite(score_att - score_def, match.temps, essais_att, essais_def,
                                      dice=match.dice)

    if action == "PENALITE":
        tenter_penalite(match, est_a)
        match.temps += 1
        coup_d_envoi(match, not est_a)
    else:
        nom_att = match.nom_a if est_a else match.nom_b
        match.log(f"{nom_att} va en pénaltouche (touche à la ligne des {match.position:.0f} m).")
        passer_en_touche(match, est_a)
        match.temps += 1


# ------------------------------------------------------------------
#  Situations
# ------------------------------------------------------------------

def phase_openplay(match):
    dice = match.dice
    att_a = match.possession == "a"
    att, dfn = ("a", "b") if att_a else ("b", "a")
    nom_att = match.nom_a if att_a else match.nom_b
    nom_def = match.nom_b if att_a else match.nom_a
    s_att = match.secteurs_a if att_a else match.secteurs_b
    s_def = match.secteurs_b if att_a else match.secteurs_a

    dt = max(0.2, dice.gaussian(0.45, 0.12))
    match.temps += dt
    maj_chrono_jaunes(match, match.cartons_a, match.nom_a, dt)
    maj_chrono_jaunes(match, match.cartons_b, match.nom_b, dt)
    tick_equipe(match, True, dt)
    tick_equipe(match, False, dt)
    log_fatigue(match, True)
    log_fatigue(match, False)
    match.phase += 1

    forme_att = forme_equipe_effective(match, att_a)
    forme_def = forme_equipe_effective(match, not att_a)
    delta = forme_att - forme_def

    from_own = dist_from_own_line(match, att_a)
    dist_goal = dist_to_goal(match, att_a)

    # 1. Coup de pied (3 intentions selon la position)
    p_kick = 0.15
    if from_own < 30:
        p_kick += 0.30
    elif from_own < 45:
        p_kick += 0.10
    if dist_goal < 30:
        p_kick -= 0.25
    if match.phase > 6:
        p_kick += 0.05
    if dice.chance(p_kick):
        intention = choisir_intention_coup_de_pied(match, att_a, from_own)
        resoudre_coup_de_pied(match, intention, att_a)
        return

    # 2. Drop goal : tentative rare, tardive, score serré, en position de tir
    ecart = (match.score_a - match.score_b) if att_a else (match.score_b - match.score_a)
    if (dist_goal <= 30 and match.phase >= 4 and match.mi_temps == 2
            and match.temps >= 60 and -3 <= ecart <= 0 and dice.chance(0.06)):
        if tenter_drop(match, att_a):
            coup_d_envoi(match, not att_a)
        else:
            match.possession = "b" if att_a else "a"
            match.position = 22.0 if att_a else 78.0
            match.situation = "open"
            match.phase = 0
        return

    # 3-4. Pénalités (hybride : delta de niveau + discipline + cumul de phase)
    disc_def = discipline_equipe(match, not att_a)
    # Plafonné à 0.30 : au-delà, la défense faible concède mais le match doit rester
    # un enchaînement de phases (et d'essais), pas une pénalité à chaque phase.
    p_pen_def = min(0.30, (max(0.11, 0.22 + delta * 0.0033)
                 + max(0.0, min(0.06, (58 - disc_def) / 100 * 0.07))
                 + 0.002 * match.phase))
    if dice.chance(p_pen_def):
        match.log(f"Faute de {nom_def} : pénalité pour {nom_att}.")
        sanctionner_faute(match, att_a)
        return
    disc_att = discipline_equipe(match, att_a)
    p_pen_att = 0.02 + max(0.0, min(0.03, (58 - disc_att) / 100 * 0.04))
    if dice.chance(p_pen_att):
        match.log(f"Faute de {nom_att} (holding on) : pénalité pour {nom_def}.")
        resoudre_penalite(match, not att_a)
        return

    # 5. Cartons
    if dice.chance(0.003):
        donner_carton_rouge(match, att_a)
        return
    if dice.chance(0.03):
        donner_carton_jaune(match, att_a)
        return

    # 6. Turnover au ruck
    if s_att and s_def:
        p_to = 0.03 * (s_def["avant"] / max(1.0, s_att["avant"]))
    else:
        p_to = 0.03
    p_to = min(0.14, p_to + 0.002 * match.phase)
    if dice.chance(p_to):
        match.possession = dfn
        match.situation = "open"
        match.phase = 0
        match.log(f"Ballon volé au ruck par {nom_def} !")
        return

    # 7. En-avant -> mêlée adverse, ou openplay adverse si grosse récupération
    handling_att = moyenne_attribut(match, att_a, "Handling")
    p_knock = 0.03 * (60.0 / max(1.0, handling_att)) + 0.0015 * match.phase
    if dice.chance(p_knock):
        match.log(f"En-avant de {nom_att} !")
        wr_def = moyenne_attribut(match, not att_a, "WorkRate")
        hd_def = moyenne_attribut(match, not att_a, "Handling")
        if wr_def >= 65 and hd_def >= 65 and dice.chance(0.5):
            match.possession = dfn
            match.situation = "open"
            match.phase = 0
            match.log(f"{nom_def} récupère et joue le ballon !")
        else:
            passer_en_melee(match, not att_a)
        return

    # 8. Line break -> essai, ou stoppé (openplay / touche / mêlée adverse)
    if s_att and s_def:
        atk_rating = forme_att + (score_secteur(s_att, POIDS_MARQUAGE) - score_secteur(s_def, POIDS_MARQUAGE))
    else:
        atk_rating = forme_att
    contest_p = dice.contest_prob(atk_rating, forme_def, 16)
    # Au-delà d'un écart de 15, les line-breaks se multiplient et portent loin
    # (ex. NZ-Japon 145-17) : à delta=55, p_break ~0.25 et gain ~46 m.
    p_break = 0.035 + max(0.0, contest_p - 0.5) * 0.10 + max(0.0, delta - 15) * 0.010
    if dist_goal <= 25 and delta >= 20:
        # Dans la zone d'en-but avec un gros écart : les breaks aboutissent (145-17)
        p_break += (delta - 20) * 0.006
    if dice.chance(p_break):
        gain = dice.gaussian(28 + max(0.0, delta) / 2.5, 10)
        if dist_goal - gain <= 0:
            ajouter_essai(match, att_a, f"ESSAI après line-break de {nom_att} !")
            coup_d_envoi(match, not att_a)
            return
        avancer(match, att_a, gain)
        match.log(f"Line-break de {nom_att} ! (ligne des {match.position:.0f} m)")
        if dice.chance(0.78):
            pass  # stoppé : openplay, même équipe, phase suivante
        elif dice.chance(0.5):
            match.log(f"{nom_att} est propulsé en touche.")
            passer_en_touche(match, not att_a)
        else:
            match.log(f"Ballon échappé par {nom_att} : mêlée pour {nom_def}.")
            passer_en_melee(match, not att_a)
        return

    # 9. Portée normale
    gain = max(-3.0, dice.gaussian(3.0 + delta / 4.0, 3.0))
    avancer(match, att_a, gain)
    if dist_to_goal(match, att_a) <= 0:
        ajouter_essai(match, att_a, f"ESSAI pour {nom_att} !")
        coup_d_envoi(match, not att_a)
    # sinon : possession inchangée, phase suivante


def resoudre_scrum(match):
    dice = match.dice
    owner_a = match.owner_setpiece == "a"
    owner, opp = ("a", "b") if owner_a else ("b", "a")
    nom_owner = match.nom_a if owner_a else match.nom_b
    nom_opp = match.nom_b if owner_a else match.nom_a
    s_owner = match.secteurs_a if owner_a else match.secteurs_b
    s_opp = match.secteurs_b if owner_a else match.secteurs_a
    if s_owner and s_opp:
        r_owner, r_opp = s_owner["avant"], s_opp["avant"]
    else:
        r_owner = match.forme_a if owner_a else match.forme_b
        r_opp = match.forme_b if owner_a else match.forme_a

    dt = max(0.4, dice.gaussian(1.1, 0.3))
    match.temps += dt
    tick_equipe(match, True, dt)
    tick_equipe(match, False, dt)
    if s_owner is None:
        r_owner = forme_equipe_effective(match, owner_a)
        r_opp = forme_equipe_effective(match, not owner_a)
    p = dice.contest_prob(r_owner, r_opp, 12)

    if dice.chance(0.14 * max(0.0, 2 * p - 1) + 0.02):
        match.log(f"Pénalité en mêlée pour {nom_owner}.")
        resoudre_penalite(match, owner_a)
        return
    if dice.chance(0.05 * (1 - p)):
        match.possession = opp
        match.situation = "open"
        match.phase = 0
        match.log(f"Ballon volé contre-la-tête par {nom_opp} !")
        return
    match.log(f"Mêlée gardée par {nom_owner}.")
    match.possession = owner
    match.situation = "open"
    match.phase = 0


def resoudre_lineout(match):
    dice = match.dice
    owner_a = match.owner_setpiece == "a"
    owner, opp = ("a", "b") if owner_a else ("b", "a")
    nom_owner = match.nom_a if owner_a else match.nom_b
    nom_opp = match.nom_b if owner_a else match.nom_a
    s_owner = match.secteurs_a if owner_a else match.secteurs_b
    s_opp = match.secteurs_b if owner_a else match.secteurs_a
    if s_owner and s_opp:
        r_owner, r_opp = s_owner["avant"], s_opp["avant"]
    else:
        r_owner = match.forme_a if owner_a else match.forme_b
        r_opp = match.forme_b if owner_a else match.forme_a

    dt = max(0.3, dice.gaussian(0.7, 0.2))
    match.temps += dt
    tick_equipe(match, True, dt)
    tick_equipe(match, False, dt)
    if s_owner is None:
        r_owner = forme_equipe_effective(match, owner_a)
        r_opp = forme_equipe_effective(match, not owner_a)
    p = dice.contest_prob(r_owner, r_opp, 12)

    if dice.chance(0.10 * (1 - p) + 0.02):
        match.possession = opp
        match.situation = "open"
        match.phase = 0
        match.log(f"Touche volée par {nom_opp} !")
        return
    match.log(f"Touche gagnée par {nom_owner} (ligne des {match.position:.0f} m).")

    dist_goal = dist_to_goal(match, owner_a)
    if dist_goal <= 8:
        p_maul = 0.32 + max(0.0, p - 0.5) * 0.3
        if dice.chance(p_maul):
            ajouter_essai(match, owner_a, f"ESSAI de maul de {nom_owner} !")
            coup_d_envoi(match, not owner_a)
            return
        avancer(match, owner_a, dice.gaussian(3, 1.5))
    match.possession = owner
    match.situation = "open"
    match.phase = 0


def simuler_phase(match):
    if match.situation == "scrum":
        resoudre_scrum(match)
    elif match.situation == "lineout":
        resoudre_lineout(match)
    else:
        phase_openplay(match)


def step(match):
    """Avance le match d'une unité de jeu. Retourne True si le match est fini."""
    # Mi-temps uniquement à un arrêt de jeu (jamais en pleine phase)
    if match.mi_temps == 1 and match.temps >= 40 and (match.situation != "open" or match.phase == 0):
        match.journal.append(f"--- MI-TEMPS ({match.score_a} - {match.score_b}) ---")
        match.mi_temps = 2
        coup_d_envoi(match, False)  # l'équipe à l'extérieur remet en jeu en 2e mi-temps
        return False
    if match.temps >= 80:
        return True
    simuler_phase(match)
    return match.temps >= 80


# ------------------------------------------------------------------
#  Entrées publiques (API inchangée)
# ------------------------------------------------------------------

def conclure_match(match):
    s = match.stats
    match.journal.append("")
    match.journal.append("=== SCORE FINAL ===")
    match.journal.append(f"{match.nom_a} {match.score_a} - {match.score_b} {match.nom_b}")
    match.journal.append(f"Détails {match.nom_a}: {s.essais_a} essai(s), {s.penalites_a} pénalité(s), {s.drops_a} drop(s), {s.jaunes_a} jaune(s), {s.rouges_a} rouge(s)")
    match.journal.append(f"Détails {match.nom_b}: {s.essais_b} essai(s), {s.penalites_b} pénalité(s), {s.drops_b} drop(s), {s.jaunes_b} jaune(s), {s.rouges_b} rouge(s)")


def afficher_journal(match):
    for ligne in match.journal:
        print(ligne)


def _jouer_match(match):
    match.journal.append(f"Le {match.nom_a} ({match.forme_a:.1f}) reçoit le {match.nom_b} ({match.forme_b:.1f}) !")
    match.journal.append("--- DÉBUT DU MATCH ---")
    coup_d_envoi(match, True)
    while not step(match):
        pass
    match.journal.append(f"--- FIN DU MATCH ({match.temps:.0f}') ---")
    conclure_match(match)
    return match


def simuler_match(equipe_a_40, equipe_b_40, nom_a="Équipe A", nom_b="Équipe B",
                  avantage_domicile=True, avantage_demi=False, seed=None):
    match = initialiser_match(equipe_a_40, equipe_b_40, nom_a, nom_b,
                              avantage_domicile=avantage_domicile, avantage_demi=avantage_demi,
                              seed=seed)
    return _jouer_match(match)


def simuler_match_joueurs(joueurs_a, joueurs_b, nom_a="Équipe A", nom_b="Équipe B",
                          avantage_domicile=True, avantage_demi=False, seed=None,
                          roles_a=None, roles_b=None, callback_renvoi=None):
    """Simule un match à partir de deux effectifs de Joueur (generateur.py).
    roles_a / roles_b : dict {nom_rôle: Joueur} désignés par le manager.
    callback_renvoi : callable(match, est_a) -> "court"|"mi"|"long", appelé à chaque
    coup d'envoi (ex. input() pour un joueur humain ; None = heuristique auto)."""
    from generateur import notes_secteurs
    forme_a = sum(j.moyenne_generale() for j in joueurs_a) / len(joueurs_a)
    forme_b = sum(j.moyenne_generale() for j in joueurs_b) / len(joueurs_b)
    match = initialiser_match(None, None, nom_a, nom_b,
                              avantage_domicile=avantage_domicile, avantage_demi=avantage_demi,
                              forme_a=forme_a, forme_b=forme_b,
                              secteurs_a=notes_secteurs(joueurs_a), secteurs_b=notes_secteurs(joueurs_b),
                              joueurs_a=joueurs_a, joueurs_b=joueurs_b,
                              roles_a=roles_a, roles_b=roles_b, seed=seed,
                              callback_renvoi=callback_renvoi)
    return _jouer_match(match)


if __name__ == "__main__":
    import generateur
    rng = random.Random(2026)
    equipe_a = generateur.generer_equipe(rng, ratings={p: 12 for p in generateur.POSTES_TITULAIRES})
    equipe_b = generateur.generer_equipe(rng, ratings={p: 6 for p in generateur.POSTES_TITULAIRES})
    # Le manager désigne les rôles de chaque équipe
    roles_a = {"buteur": equipe_a[9], "capitaine": equipe_a[7]}
    roles_b = {"buteur": equipe_b[9], "capitaine": equipe_b[7]}
    match = simuler_match_joueurs(equipe_a, equipe_b, "Equipe 12", "Equipe 6",
                                  seed=42, roles_a=roles_a, roles_b=roles_b)
    afficher_journal(match)
