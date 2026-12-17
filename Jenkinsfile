pipeline {
    agent any

    environment {
        IMAGE_NAME      = 'serverpulse-monitor'
        CONTAINER_NAME  = 'serverpulse-app'
        APP_PORT        = '5000'
        PYTHON_BIN      = 'python3'
    }

    stages {
        stage('1. Checkout Source Code') {
            steps {
                checkout scm
                echo 'Source code checked out successfully.'
            }
        }

        stage('2. Install Dependencies') {
            steps {
                sh '''
                    ${PYTHON_BIN} -m venv .venv || true
                    . .venv/bin/activate || true
                    pip install --upgrade pip
                    pip install -r requirements.txt
                '''
            }
        }

        stage('3. Run Application Tests') {
            steps {
                sh '''
                    . .venv/bin/activate || true
                    SERVERPULSE_DISABLE_COLLECTOR=1 ${PYTHON_BIN} -m pytest tests/test_app.py -v
                '''
            }
        }

        stage('4. Build Docker Image') {
            steps {
                sh '''
                    docker build -t ${IMAGE_NAME}:${BUILD_NUMBER} -t ${IMAGE_NAME}:latest .
                '''
            }
        }

        stage('5. Deploy Application') {
            steps {
                sh '''
                    docker rm -f ${CONTAINER_NAME} || true
                    docker run -d \
                        --name ${CONTAINER_NAME} \
                        -p ${APP_PORT}:5000 \
                        --restart unless-stopped \
                        ${IMAGE_NAME}:latest
                    sleep 3
                    curl -f http://localhost:${APP_PORT}/api/health-check
                '''
            }
        }
    }

    post {
        success {
            echo "SERVERPULSE pipeline #${BUILD_NUMBER} completed and deployed on port ${APP_PORT}."
        }
        failure {
            echo "SERVERPULSE pipeline #${BUILD_NUMBER} failed. Review console output for details."
        }
    }
}
