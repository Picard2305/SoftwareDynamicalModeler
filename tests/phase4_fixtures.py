from test_phase4_api_queue import END, START, event


def outcomes(kind, **fields):
    ids = [f'unit-{i}' for i in range(4)]
    records = [(END, event('inventory', END, ids=ids, start_ns=START, end_ns=END))]
    for name in ids:
        records.append((END, event('admission', START, operation_id=name)))
        records.append((END, event(kind, END, operation_id=name, outcome='success', **fields)))
    return ids, records


def change_last(records, **values):
    receipt, data = records[-1]
    records[-1] = (receipt, {**data, **values})
