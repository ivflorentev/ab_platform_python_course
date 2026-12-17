import csv
import os
from pathlib import Path
from typing import Literal
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core import (
    BalanceValidator,
    BinaryAnalyzer,
    Conflict,
    Experiment,
    MDECalculator,
    SplitterFactory,
    read_outcomes,
    read_users,
)
from repository import ExperimentRepository, ExperimentNotFound

WEB = Path(__file__).parent / "templates"
SplitMethod = Literal["random", "stratified", "matched_pairs"]


class CreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    method: SplitMethod = "random"
    seed: int = Field(default=42, ge=0, le=2**32 - 1)
    csv: str = Field(max_length=1_000_000)


class MDERequest(BaseModel):
    baseline: float = Field(gt=0, lt=1)
    n_total: int = Field(ge=4, le=10000)
    alpha: float = Field(default=0.05, ge=0.001, le=0.2)
    power: float = Field(default=0.8, ge=0.5, le=0.99)


class OutcomesRequest(BaseModel):
    csv: str = Field(max_length=1_000_000)


class ExperimentService:
    def __init__(self, repository, validator=None, analyzer=None):
        self.repository = repository
        self.validator = validator or BalanceValidator()
        self.analyzer = analyzer or BinaryAnalyzer()

    def create(self, data: CreateRequest):
        users = read_users(data.csv)
        name = data.name.strip()
        if not name:
            raise ValueError("Enter an experiment name")
        method, seed = data.method, data.seed
        allocation = SplitterFactory.create(method).allocate(users, seed)
        experiment = Experiment(
            name, method, seed, tuple(users), allocation.groups, allocation.pairs
        )
        self.repository.add(experiment)
        return self.view(experiment)

    def recent(self):
        return [
            self.view(experiment, detail=False)
            for experiment in self.repository.recent()
        ]

    def get(self, experiment_id: str):
        return self.view(self.repository.get(experiment_id))

    def export(self, experiment_id: str):
        return self.repository.get(experiment_id).allocation_csv()

    def finish(self, experiment_id: str, outcomes: dict[str, int]):
        experiment = self.repository.get(experiment_id)
        experiment.complete(outcomes, self.analyzer)
        self.repository.complete(experiment)
        return self.view(experiment)

    def view(self, experiment, detail=True):
        data = experiment.summary()
        data["n_pairs"] = len(set(experiment.pairs.values()))
        data["n_a"] = sum(g == "A" for g in experiment.groups.values())
        data["n_b"] = len(experiment.groups) - data["n_a"]
        if detail:
            data["balance"] = self.validator.calculate(
                experiment.users, experiment.groups
            )
            data["score_balance"] = self.validator.score_balance(
                experiment.users, experiment.groups
            )
        return data


def create_app(db_path=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.service = ExperimentService(
            ExperimentRepository(db_path or os.getenv("AB_LAB_DB", "ab_lab.db"))
        )
        yield

    app = FastAPI(
        title="AB Lab",
        version="1.4.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )

    app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")

    @app.exception_handler(ValueError)
    @app.exception_handler(csv.Error)
    async def invalid(request, exc):
        return JSONResponse(
            {"detail": str(exc)}, status_code=409 if isinstance(exc, Conflict) else 422
        )

    @app.exception_handler(ExperimentNotFound)
    async def missing(request, exc):
        return JSONResponse({"detail": "Experiment not found"}, status_code=404)

    def service(request: Request):
        return request.app.state.service

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB / "index.html")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/mde")
    def mde(data: MDERequest):
        return MDECalculator().calculate(
            data.baseline, data.n_total, data.alpha, data.power
        )

    @app.get("/api/experiments")
    def experiments(request: Request):
        return service(request).recent()

    @app.post("/api/experiments", status_code=201)
    def create(data: CreateRequest, request: Request):
        return service(request).create(data)

    @app.get("/api/experiments/{experiment_id}")
    def get(experiment_id: str, request: Request):
        return service(request).get(experiment_id)

    @app.post("/api/experiments/{experiment_id}/analyze")
    def analyze(experiment_id: str, data: OutcomesRequest, request: Request):
        return service(request).finish(experiment_id, read_outcomes(data.csv))

    @app.get("/api/experiments/{experiment_id}/allocation")
    def export(experiment_id: str, request: Request):
        return Response(
            service(request).export(experiment_id),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="allocation.csv"'},
        )

    return app


app = create_app()
