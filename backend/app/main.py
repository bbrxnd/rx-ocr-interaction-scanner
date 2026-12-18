import asyncio
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.evidence import load_data, normalize, parse_names, retrieve
from app.providers import ProviderError, get_provider
from app.ocr import MAX_BYTES, OCRError, extract_text
from app.check import Medication, find_interactions, label_allergy_matches
from app.profiles import RxCUI, init_database, router as profiles_router

load_dotenv(Path(__file__).resolve().parents[1] / '.env')
from .explain import router as explain_router

RXNORM_API = "https://rxnav.nlm.nih.gov/REST"
RXNORM_TIMEOUT_SECONDS = 10.0
MAX_CONCEPTS = 8
OPENFDA_API = "https://api.fda.gov/drug/label.json"
DAILYMED_LABEL_URL = "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid="
LABEL_SECTIONS = {
    # Prescription labels
    "boxed_warning": "Boxed warning",
    "contraindications": "Contraindications",
    "warnings_and_cautions": "Warnings and precautions",
    "warnings": "Warnings",
    "precautions": "Precautions",
    "drug_interactions": "Drug interactions",
    # Over-the-counter "Drug Facts" labels
    "do_not_use": "Do not use",
    "ask_doctor": "Ask a doctor before use",
    "ask_doctor_or_pharmacist": "Ask a doctor or pharmacist before use",
    "when_using": "When using this product",
    "stop_use": "Stop use and ask a doctor",
    "adverse_reactions": "Adverse reactions",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await run_in_threadpool(init_database)
    yield


app = FastAPI(
    title="Medication Interaction Explainer API",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(explain_router)
app.include_router(profiles_router)

@app.post('/api/ocr')
async def scan_image(file: UploadFile = File(...)) -> dict:
    """Extract text locally; the user must review it before use."""
    try:
        data = await file.read(MAX_BYTES + 1)
        text = await run_in_threadpool(extract_text, data)
    except OCRError as error:
        raise HTTPException(status_code=error.status, detail=error.message) from error
    finally:
        await file.close()
    return {'text': text}


class EvidenceRequest(BaseModel):
    names: list[str] = Field(min_length=2, max_length=6)
    confirmed: bool


@app.post('/api/evidence')
def medication_evidence(request: EvidenceRequest) -> dict:
    """Compare confirmed, exact catalog ingredients against curated evidence."""
    if not request.confirmed:
        raise HTTPException(status_code=422, detail='Confirm the ingredient list before continuing.')
    if any('\n' in name or '\r' in name for name in request.names):
        raise HTTPException(status_code=422, detail='Enter one ingredient per item.')
    try:
        names = parse_names('\n'.join(request.names))
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    data = load_data()
    medications, unknown = normalize(names, data)
    if unknown:
        raise HTTPException(status_code=422, detail='Unrecognized ingredients: ' + ', '.join(unknown))
    records, uncovered = retrieve(medications, data)
    explanation = None
    error = None
    if records:
        try:
            result = get_provider().explain(records)
            explanation = {'findings': result.findings, 'label': result.label, 'generated': result.generated}
        except ProviderError as exc:
            error = str(exc)
    return {'medications': medications, 'records': records, 'uncovered': uncovered,
            'explanation': explanation, 'explanation_error': error}


async def _rxnorm_get(
    client: httpx.AsyncClient,
    path: str,
    params: dict[str, str] | None = None,
) -> dict:
    response = await client.get(f"{RXNORM_API}{path}", params=params)
    response.raise_for_status()
    return response.json()


async def _openfda_get(client: httpx.AsyncClient, search: str) -> list[dict]:
    """Return up to 25 matching labels, newest first, or [] when nothing matches."""
    response = await client.get(
        OPENFDA_API,
        params={"search": search, "limit": "25", "sort": "effective_time:desc"},
    )
    if response.status_code == 404:  # openFDA answers 404 when no label matches
        return []
    response.raise_for_status()
    return response.json().get("results", [])


def _quoted(term: str) -> str:
    return term.replace('"', r'\"')


def _label_values(label: dict, field: str) -> list[str]:
    values = label.get(field, [])
    if isinstance(values, str):
        values = [values]
    return [value for value in values if isinstance(value, str) and value.strip()]


def _label_ingredients(label: dict) -> list[str]:
    """Active ingredients on a label, lowercased, e.g. ["lisinopril", "hydrochlorothiazide"]."""
    openfda = label.get("openfda", {})
    names = _label_values(openfda, "substance_name")
    if not names:
        names = [
            part
            for generic_name in _label_values(openfda, "generic_name")
            for part in re.split(r",|/|\band\b", generic_name, flags=re.IGNORECASE)
        ]
    return [name.casefold().strip() for name in names if name.strip()]


def _has_same_ingredients(label: dict, ingredients: list[str]) -> bool:
    """True if the label has every wanted ingredient and no other active ingredient.

    This stops a plain lisinopril lookup from returning a lisinopril + hydrochlorothiazide
    label. Salt forms still count: "atorvastatin" matches "atorvastatin calcium".
    """
    wanted = [value.casefold().strip() for value in ingredients if value.strip()]
    on_label = _label_ingredients(label)
    if not wanted or not on_label:
        return False
    every_wanted_found = all(any(w in name for name in on_label) for w in wanted)
    nothing_extra = all(any(w in name for w in wanted) for name in on_label)
    return every_wanted_found and nothing_extra


def _is_oral(label: dict) -> bool:
    return "ORAL" in {route.upper() for route in _label_values(label.get("openfda", {}), "route")}


def _brand_search_term(concept_name: str) -> str:
    """Remove strength and dosage-form text from a branded RxNorm name."""
    strength = re.search(
        r"\s+\d+(?:\.\d+)?\s*(?:mg|mcg|μg|ug|g|kg|ml|mL|l|meq|iu|units?|%)\b",
        concept_name,
        flags=re.IGNORECASE,
    )
    return concept_name[:strength.start()].strip() if strength else concept_name.strip()


def _brand_matches_concept(label: dict, concept_name: str) -> bool:
    normalized_concept = concept_name.casefold().strip()
    return any(
        normalized_concept == name.casefold().strip()
        or normalized_concept.startswith(name.casefold().strip() + " ")
        for name in _label_values(label.get("openfda", {}), "brand_name")
        if name.strip()
    )


async def _find_fda_label(
    client: httpx.AsyncClient,
    rxcui: str,
    ingredients: list[str],
    concept_name: str,
) -> tuple[dict | None, str | None]:
    """Pick the newest FDA label for an RxNorm concept, trying the most exact match first.

    1. Exact product: each label lists the RxCUIs of the products it covers, so this works
       when the user picked a product such as "lisinopril 10 MG Oral Tablet".
    2. Brand name, for brands such as "Advil" (only labels with the same ingredients).
    3. Active ingredients: only labels with exactly the same ingredients, by mouth first.
    """
    by_rxcui = await _openfda_get(client, f'openfda.rxcui:"{_quoted(rxcui)}"')
    if by_rxcui:
        same = [label for label in by_rxcui if _has_same_ingredients(label, ingredients)]
        return (same or by_rxcui)[0], "exact product (RxCUI)"

    brand = _brand_search_term(concept_name)
    if brand and brand.casefold() not in {value.casefold().strip() for value in ingredients}:
        brand_labels = [
            label
            for label in await _openfda_get(client, f'openfda.brand_name:"{_quoted(brand)}"')
            if _brand_matches_concept(label, concept_name)
            and (not ingredients or _has_same_ingredients(label, ingredients))
        ]
        if brand_labels:
            return brand_labels[0], "brand name"

    candidates: dict[str, dict] = {}
    for ingredient in ingredients:
        for label in await _openfda_get(client, f'openfda.generic_name:"{_quoted(ingredient)}"'):
            if label.get("id"):
                candidates[label["id"]] = label
    same = [label for label in candidates.values() if _has_same_ingredients(label, ingredients)]
    if same:
        same.sort(key=lambda label: (_is_oral(label), label.get("effective_time", "")), reverse=True)
        return same[0], "active ingredient"
    return None, None


def _format_label(label: dict, match_basis: str) -> dict:
    sections = []
    for field, title in LABEL_SECTIONS.items():
        for passage in _label_values(label, field):
            sections.append({"section": title, "text": passage})

    openfda = label.get("openfda", {})
    label_id = label.get("id")
    set_id = label.get("set_id")
    if set_id:
        source_url = DAILYMED_LABEL_URL + set_id  # human-readable label page
    elif label_id:
        source_url = f"https://api.fda.gov/drug/label.json?search=id:%22{label_id}%22"
    else:
        source_url = OPENFDA_API
    return {
        "match_basis": match_basis,
        "metadata": {
            "brand_name": openfda.get("brand_name", []),
            "generic_name": openfda.get("generic_name", []),
            "manufacturer_name": openfda.get("manufacturer_name", []),
            "effective_time": label.get("effective_time"),
            "set_id": set_id,
            "id": label_id,
        },
        "source_url": source_url,
        "sections": sections,
    }

async def _get_concept(
    client: httpx.AsyncClient,
    rxcui: str,
    semaphore: asyncio.Semaphore,
) -> dict:
    async with semaphore:
        properties_result, related_result = await asyncio.gather(
            _rxnorm_get(client, f"/rxcui/{rxcui}/properties.json"),
            _rxnorm_get(
                client,
                f"/rxcui/{rxcui}/related.json",
                {"tty": "IN PIN"},
            ),
        )

    properties = properties_result.get("properties")
    if not properties:
        raise ValueError(f"RxNorm returned no properties for RxCUI {rxcui}.")

    ingredients = []
    for group in related_result.get("relatedGroup", {}).get("conceptGroup", []):
        if group.get("tty") in {"IN", "PIN"}:
            ingredients.extend(group.get("conceptProperties", []))

    unique_ingredients = {
        ingredient["rxcui"]: ingredient
        for ingredient in ingredients
        if ingredient.get("rxcui")
    }
    return {
        **properties,
        "ingredients": list(unique_ingredients.values()),
    }


async def _search_rxnorm(name: str) -> list[dict]:
    timeout = httpx.Timeout(RXNORM_TIMEOUT_SECONDS)
    async with httpx.AsyncClient(timeout=timeout, headers={"Accept": "application/json"}) as client:
        exact_result = await _rxnorm_get(
            client,
            "/rxcui.json",
            {"name": name, "search": "2", "allsrc": "0"},
        )
        rxcuis = exact_result.get("idGroup", {}).get("rxnormId", [])

        if not rxcuis:
            approximate_result = await _rxnorm_get(
                client,
                "/approximateTerm.json",
                {"term": name, "maxEntries": "10", "option": "1"},
            )
            candidates = approximate_result.get("approximateGroup", {}).get("candidate", [])
            rxcuis = list(dict.fromkeys(
                candidate["rxcui"]
                for candidate in candidates
                if candidate.get("rxcui")
            ))

        semaphore = asyncio.Semaphore(4)
        concept_results = await asyncio.gather(
            *(
                _get_concept(client, rxcui, semaphore)
                for rxcui in rxcuis[:MAX_CONCEPTS]
            ),
            return_exceptions=True,
        )

    concepts = [result for result in concept_results if isinstance(result, dict)]
    if concept_results and not concepts:
        first_error = next(
            (result for result in concept_results if isinstance(result, Exception)),
            None,
        )
        if first_error:
            raise first_error
    return concepts


@app.get("/api/health")
def health() -> dict:
    """Check that the backend is running."""
    return {
        "status": "ok",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/rxnorm/search")
async def search_rxnorm(name: str = Query(..., min_length=1, max_length=200)) -> dict:
    """Find RxNorm concepts for a medication name and include related ingredients."""
    medication_name = name.strip()
    if not medication_name:
        raise HTTPException(status_code=422, detail="Medication name cannot be blank.")

    try:
        concepts = await _search_rxnorm(medication_name)
    except httpx.TimeoutException as error:
        raise HTTPException(status_code=504, detail="RxNorm did not respond in time.") from error
    except httpx.HTTPStatusError as error:
        raise HTTPException(
            status_code=502,
            detail=f"RxNorm returned HTTP {error.response.status_code}.",
        ) from error
    except (httpx.RequestError, ValueError) as error:
        raise HTTPException(status_code=502, detail="Could not retrieve results from RxNorm.") from error

    return {"concepts": concepts}


@app.get("/api/fda/label")
async def get_fda_label(rxcui: str = Query(..., min_length=1, max_length=20, pattern=r"^\d+$")) -> dict:
    """Find FDA labeling for a selected RxNorm concept and return source passages."""
    timeout = httpx.Timeout(RXNORM_TIMEOUT_SECONDS)
    try:
        async with httpx.AsyncClient(timeout=timeout, headers={"Accept": "application/json"}) as client:
            concept = await _get_concept(client, rxcui, asyncio.Semaphore(1))
             # Match labels on base ingredients (IN) only; salt names (PIN) are for display.
            ingredients = [
                item["name"] for item in concept.get("ingredients", [])
                if item.get("tty") == "IN" and item.get("name")
            ]
            label, match_basis = await _find_fda_label(client, rxcui, ingredients, concept.get("name", ""))
            
    except httpx.TimeoutException as error:
        raise HTTPException(status_code=504, detail="FDA or RxNorm did not respond in time.") from error
    except httpx.HTTPStatusError as error:
        raise HTTPException(
            status_code=502,
            detail=f"FDA or RxNorm returned HTTP {error.response.status_code}.",
        ) from error
    except (httpx.RequestError, ValueError) as error:
        raise HTTPException(status_code=502, detail="Could not retrieve the FDA label.") from error

    if label is None or match_basis is None:
        return {"matched": False, "rxcui": rxcui, "label": None}
    return {
        "matched": True,
        "rxcui": rxcui,
        "label": _format_label(label, match_basis),
    }

# ---- Interaction check across a medication list ----

RXCLASS_PARAMS = {"relaSource": "FDASPL", "relas": "has_EPC"}  # FDA "established pharmacologic class"
class CheckRequest(BaseModel):
    rxcuis: list[RxCUI] = Field(min_length=2, max_length=10)
    allergies: list[str] = Field(default_factory=list, max_length=30)


async def _drug_classes(client: httpx.AsyncClient, ingredient_rxcuis: list[str]) -> list[str]:
    """FDA drug classes for the ingredients, e.g. ["Nonsteroidal Anti-inflammatory Drug"].

    Classes only add extra match words, so if RxClass fails the check still runs on names.
    """
    results = await asyncio.gather(
        *(
            _rxnorm_get(client, "/rxclass/class/byRxcui.json", {"rxcui": rxcui, **RXCLASS_PARAMS})
            for rxcui in ingredient_rxcuis
        ),
        return_exceptions=True,
    )
    classes: list[str] = []
    for result in results:
        if not isinstance(result, dict):
            continue
        for item in result.get("rxclassDrugInfoList", {}).get("rxclassDrugInfo", []):
            name = item.get("rxclassMinConceptItem", {}).get("className")
            if name and name not in classes:
                classes.append(name)
    return classes


def _brand_name(concept: dict) -> str | None:
    """"Advil" for a brand concept, or the [Brand] part of a branded product name."""
    if concept.get("tty") == "BN":
        return concept.get("name")
    bracket = re.search(r"\[([^\]]+)\]\s*$", concept.get("name", ""))
    return bracket.group(1) if bracket else None


async def _load_medication(
    client: httpx.AsyncClient,
    rxcui: str,
    semaphore: asyncio.Semaphore,
) -> tuple[Medication, dict | None]:
    """Look up one medication's ingredients, drug classes, and FDA label."""
    async with semaphore:
        concept = await _get_concept(client, rxcui, asyncio.Semaphore(1))
        base = [item for item in concept.get("ingredients", []) if item.get("tty") == "IN" and item.get("name")]
        ingredients = [item["name"] for item in base]
        (label, match_basis), classes = await asyncio.gather(
            _find_fda_label(client, rxcui, ingredients, concept.get("name", "")),
            _drug_classes(client, [item["rxcui"] for item in base if item.get("rxcui")]),
        )
    formatted = _format_label(label, match_basis) if label and match_basis else None
    medication = Medication(
        rxcui=rxcui,
        name=concept.get("name") or rxcui,
        ingredients=ingredients,
        classes=classes,
        brand=_brand_name(concept),
        label=label,
        source_url=formatted["source_url"] if formatted else None,
    )
    return medication, formatted


@app.post("/api/check")
async def check_interactions(request: CheckRequest) -> dict:
    """Find label passages where one medication's FDA label mentions another one on the list."""
    rxcuis = list(dict.fromkeys(request.rxcuis))
    if len(rxcuis) < 2:
        raise HTTPException(status_code=422, detail="Add at least two different medications.")

    timeout = httpx.Timeout(RXNORM_TIMEOUT_SECONDS)
    semaphore = asyncio.Semaphore(3)  # stay well under RxNav's 20 requests/second limit
    try:
        async with httpx.AsyncClient(timeout=timeout, headers={"Accept": "application/json"}) as client:
            loaded = await asyncio.gather(*(_load_medication(client, rxcui, semaphore) for rxcui in rxcuis))
    except httpx.TimeoutException as error:
        raise HTTPException(status_code=504, detail="FDA or RxNorm did not respond in time.") from error
    except httpx.HTTPStatusError as error:
        raise HTTPException(
            status_code=502,
            detail=f"FDA or RxNorm returned HTTP {error.response.status_code}.",
        ) from error
    except (httpx.RequestError, ValueError) as error:
        raise HTTPException(status_code=502, detail="Could not look up the medications.") from error

    medications = [medication for medication, _ in loaded]
    return {
        "medications": [
            {
                "rxcui": medication.rxcui,
                "name": medication.name,
                "ingredients": medication.ingredients,
                "drug_groups": medication.groups,
                "label": formatted,
            }
            for medication, formatted in loaded
        ],
        "pairs": find_interactions(medications),
        "allergy_matches": [match for medication in medications
                            for match in label_allergy_matches(medication, request.allergies)],
    }
