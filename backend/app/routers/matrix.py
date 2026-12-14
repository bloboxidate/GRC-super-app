"""Import a communication matrix (CSV or Excel) into firewall rules for the request form. Stateless: nothing is
stored, the browser keeps the result in its draft. See `app/matrix_import.py` for the rules."""
import csv
import io
import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile

from .. import matrix_import as mi
from ..auth import User, get_current_user
from ..schemas import MatrixFieldOut, MatrixImportOut, MatrixRowError

router = APIRouter(prefix="/api")


@router.post("/matrix/import", response_model=MatrixImportOut)
def import_matrix(
    file: UploadFile = File(...),
    mapping: str | None = Form(default=None),
    user: User = Depends(get_current_user),
):
    """Parse the file. Without `mapping` (a JSON object: field key -> column index or null) the columns are matched
    by their header names; send the mapping back, edited, to re-read the same file with different columns."""
    data = file.file.read(mi.MAX_FILE_BYTES + 1)
    try:
        headers, body = mi.read_table(file.filename or "", data)
        if mapping:
            try:
                chosen = json.loads(mapping)
            except ValueError:
                raise mi.MatrixFileError("The column mapping isn't valid JSON.")
            if not isinstance(chosen, dict):
                raise mi.MatrixFileError("The column mapping must be an object.")
            used = mi.check_mapping(chosen, len(headers))
        else:
            used = mi.suggest_mapping(headers)
    except mi.MatrixFileError as e:
        raise HTTPException(status_code=422, detail=e.message)

    rules, errors, bad = [], [], 0
    too_many = len(body) > mi.MAX_ROWS
    for row_no, cells in body[: mi.MAX_ROWS]:
        try:
            rules.append(mi.row_to_rule(cells, used))
        except mi.RowProblems as p:
            bad += 1
            errors += [MatrixRowError(row=row_no, field=f, message=m) for f, m in p.problems]
    return MatrixImportOut(
        filename=mi.clean_filename(file.filename), headers=headers,
        fields=[MatrixFieldOut(key=k, label=label) for k, (label, _) in mi.FIELDS.items()],
        mapping=used, preview=[cells for _, cells in body[:5]], total_rows=len(body),
        rules=rules, errors=errors[:200], bad_rows=bad, too_many_rows=too_many)


@router.get("/matrix/template")
def matrix_template(user: User = Depends(get_current_user)):
    """A CSV with the expected column names and one example row."""
    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(mi.TEMPLATE_HEADER)
    writer.writerow(mi.TEMPLATE_EXAMPLE)
    return Response(content="﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="communication-matrix-template.csv"'})
