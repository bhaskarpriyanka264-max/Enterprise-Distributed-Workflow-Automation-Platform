from datetime import timedelta

from fastapi.testclient import TestClient

from app import main, scheduler, worker
from app.database import SessionLocal
from app.models import Workflow, utc_now


def test_api_login_workflow_crud_and_queue(monkeypatch):
    queued = []
    scheduled = []
    monkeypatch.setattr(main, 'enqueue_execution', lambda execution_id, trigger_type='manual': queued.append((execution_id, trigger_type)) or '1-0')
    monkeypatch.setattr(scheduler, 'enqueue_execution', lambda execution_id, trigger_type='manual': scheduled.append((execution_id, trigger_type)) or '2-0')

    with TestClient(main.app) as client:
        home = client.get('/')
        assert home.status_code == 200 and 'FlowOps' in home.text
        login = client.post('/api/auth/login', json={'username': 'admin', 'password': 'ChangeMe123!'})
        assert login.status_code == 200
        token = login.json()['access_token']
        headers = {'Authorization': f'Bearer {token}'}

        me = client.get('/api/auth/me', headers=headers)
        assert me.status_code == 200 and me.json()['username'] == 'admin'

        payload = {
            'name': 'API integration workflow',
            'description': 'Created by the automated API test.',
            'enabled': True,
            'interval_seconds': None,
            'max_retries': 1,
            'steps': [
                {'action': 'set', 'key': 'value', 'value': 7},
                {'action': 'math', 'key': 'doubled', 'operation': 'multiply', 'left': '{{value}}', 'right': 2},
                {'action': 'log', 'message': 'Result is {{doubled}}'},
            ],
        }
        created = client.post('/api/workflows', json=payload, headers=headers)
        assert created.status_code == 201
        workflow = created.json()
        assert workflow['name'] == payload['name']
        assert len(workflow['steps']) == 3

        run = client.post(f"/api/workflows/{workflow['id']}/run", json={'input_data': {'request_id': 'test-001'}}, headers=headers)
        assert run.status_code == 202
        execution_id = run.json()['id']
        assert queued == [(execution_id, 'manual')]

        detail = client.get(f'/api/executions/{execution_id}', headers=headers)
        assert detail.status_code == 200
        assert detail.json()['status'] == 'queued'
        assert detail.json()['input_data']['request_id'] == 'test-001'

        # Exercise the real worker execution function without requiring a Redis daemon.
        worker.process_execution(execution_id, 'manual')
        completed = client.get(f'/api/executions/{execution_id}', headers=headers).json()
        assert completed['status'] == 'succeeded'
        assert completed['result']['doubled'] == 14
        assert any('Result is 14' in item['message'] for item in completed['logs'])

        invalid = client.post('/api/workflows', json={**payload, 'steps': [{'action': 'unknown'}]}, headers=headers)
        assert invalid.status_code == 422
        blank_name = client.post('/api/workflows', json={**payload, 'name': '   '}, headers=headers)
        assert blank_name.status_code == 422

        # Exercise the scheduler's due-workflow query and dispatch path.
        scheduled_payload = {**payload, 'name': 'Due scheduled workflow', 'interval_seconds': 60}
        scheduled_workflow = client.post('/api/workflows', json=scheduled_payload, headers=headers)
        assert scheduled_workflow.status_code == 201
        scheduled_workflow_id = scheduled_workflow.json()['id']
        with SessionLocal() as db:
            due_workflow = db.get(Workflow, scheduled_workflow_id)
            due_workflow.next_run_at = utc_now() - timedelta(seconds=5)
            db.commit()
        assert scheduler.dispatch_due_workflows() == 1
        assert len(scheduled) == 1 and scheduled[0][1] == 'schedule'

        listing = client.get('/api/workflows', headers=headers)
        assert listing.status_code == 200
        assert any(item['id'] == workflow['id'] for item in listing.json())

        delete = client.delete(f"/api/workflows/{workflow['id']}", headers=headers)
        assert delete.status_code == 204
        # Execution history remains queryable after deleting the workflow definition.
        assert client.get(f'/api/executions/{execution_id}', headers=headers).status_code == 200


def test_api_requires_authentication():
    with TestClient(main.app) as client:
        response = client.get('/api/workflows')
        assert response.status_code == 401
