pipeline {
  agent none
  options {
    timestamps()
    disableConcurrentBuilds()
    buildDiscarder(logRotator(numToKeepStr: '30'))
    timeout(time: 5, unit: 'HOURS')
    skipDefaultCheckout(true)
  }
  parameters {
    string(name: 'GIT_REF', defaultValue: '', description: 'Optional branch, tag, or PR ref to test. Empty uses the polled SCM revision.')
    string(name: 'PR_TARGET', defaultValue: '', description: 'For a manual PR number, set its target branch (dev enables the ARM64 PR smoke lane).')
    string(name: 'PR_SHA', defaultValue: '', description: 'Optional PR head SHA used by the scheduled PR scanner.')
    booleanParam(name: 'PUBLISH_IMAGES', defaultValue: false, description: 'Push Docker Hub images. Requires Jenkins credential dockerhub (username/password).')
  }
  environment {
    DOCKERHUB_REPO = 'mccloud/subgen'
  }
  stages {
    stage('Checkout') {
      agent { label 'built-in' }
      steps {
        checkout scm
        script {
          if (params.GIT_REF?.trim()) {
            if (params.GIT_REF ==~ /[0-9]+/ && params.PR_TARGET in ['main', 'dev']) {
              sh 'git fetch origin +refs/heads/*:refs/remotes/origin/* --prune'
              sh "git fetch origin '+refs/pull/${params.GIT_REF}/head:refs/remotes/origin/pr/${params.GIT_REF}'"
              sh "git checkout --force 'refs/remotes/origin/pr/${params.GIT_REF}'"
              if (params.PR_TARGET in ['main', 'dev']) {
                env.RUN_DOCKER_PR = sh(script: "git diff --name-only origin/${params.PR_TARGET}...HEAD | grep -E '^(Dockerfile\\.whispercpp|requirements\\.whispercpp\\.txt|subgen\\.py|language_code\\.py|launcher\\.py|entrypoint\\.sh|\\.github/workflows/(build_JETSON|arm64_smoke)\\.yml)\$' >/dev/null && echo true || echo false", returnStdout: true).trim()
              }
            } else {
              sh 'git fetch origin +refs/heads/*:refs/remotes/origin/* --prune'
              sh "git checkout --force '${params.GIT_REF.replaceAll("'", "")}'"
            }
          }
          if (params.GIT_REF?.trim() && !(params.GIT_REF ==~ /[0-9]+/ && params.PR_TARGET in ['main', 'dev'])) {
            env.BUILD_REF = params.GIT_REF.trim()
          } else if (params.GIT_REF ==~ /[0-9]+/ && params.PR_TARGET in ['main', 'dev']) {
            env.BUILD_REF = sh(script: 'git rev-parse --short HEAD', returnStdout: true).trim()
          } else {
            def sourceRef = env.GIT_BRANCH ?: sh(script: 'git symbolic-ref --short HEAD || git rev-parse --short HEAD', returnStdout: true).trim()
            env.BUILD_REF = sourceRef.replaceFirst('^(refs/remotes/)?origin/', '')
          }
          echo "Jenkins source ref: ${env.BUILD_REF}"
          if (params.PR_SHA?.trim()) {
            def checkedOut = sh(script: 'git rev-parse HEAD', returnStdout: true).trim()
            if (checkedOut != params.PR_SHA.trim()) error("PR head moved: expected ${params.PR_SHA}, got ${checkedOut}")
          }
          env.SUBGEN_VERSION = sh(script: "grep -oP \"subgen_version\\s*=\\s*'\\K[^']+\" subgen.py", returnStdout: true).trim()
        }
        stash name: 'subgen-source', includes: '**', excludes: '.git/**'
      }
    }
    stage('Linux tests') {
      agent { label 'built-in' }
      steps {
        catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
          sh "docker run --rm -v \"\$(pwd):/w\" -w /w python:3.11-bookworm bash -lc 'apt-get update -qq && apt-get install -y -qq ffmpeg >/dev/null && pip install -q -r requirements-test.txt && pytest tests/ -v --tb=short --timeout=60'"
        }
        catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
          sh "docker run --rm -v \"\$(pwd):/w\" -w /w python:3.12-bookworm bash -lc 'apt-get update -qq && apt-get install -y -qq ffmpeg >/dev/null && pip install -q -r requirements-test.txt && pytest tests/ -v --tb=short --timeout=60'"
        }
        catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
          sh "docker run --rm -v \"\$(pwd):/w\" -w /w python:3.11-slim bash -lc 'pip install -q ruff==0.15.12 && ruff check --ignore E402,PLW1508 subgen.py language_code.py && ruff check --select I --ignore E402,PLW1508 subgen.py language_code.py'"
        }
      }
      post { always { archiveArtifacts artifacts: '.pytest_cache/**', allowEmptyArchive: true } }
    }
    stage('Windows tests') {
      agent { label 'win-x64-01' }
      steps {
        catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
          deleteDir()
          unstash 'subgen-source'
          script {
            def ffmpegBin = powershell(returnStdout: true, script: '''
              $ErrorActionPreference = 'Stop'
              Invoke-WebRequest -Uri 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile 'ffmpeg-portable.zip'
              Expand-Archive -Path 'ffmpeg-portable.zip' -DestinationPath 'ffmpeg-portable' -Force
              $exe = Get-ChildItem 'ffmpeg-portable' -Filter 'ffmpeg.exe' -Recurse | Select-Object -First 1
              if (-not $exe) { throw 'ffmpeg.exe not found in portable archive' }
              $exe.DirectoryName
            ''').trim()
            env.PATH = "${ffmpegBin};${env.PATH}"
          }
          bat 'where ffmpeg'
          bat 'py -3.11 -m venv .venv-win'
          bat '.venv-win\\Scripts\\python -m pip install -r requirements-test.txt'
          bat '.venv-win\\Scripts\\python -m pytest tests/ -v --tb=short --timeout=60'
        }
      }
    }
    stage('Docker image builds') {
      when { expression { env.BUILD_REF in ['main', 'dev'] } }
      agent { label 'built-in' }
      steps {
        catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') { sh '''
          set -eu
          docker buildx create --name subgen-ci --use 2>/dev/null || docker buildx use subgen-ci
          docker buildx inspect --bootstrap
          for backend in cpu vulkan; do
            for arch in amd64 arm64; do
              docker buildx build --platform "linux/$arch" --load --file Dockerfile.whispercpp \\
                --build-arg "GGML_BACKEND=$backend" --build-arg "SUBGEN_BRANCH=$BUILD_REF" \\
                --tag "subgen:ci-$backend-$arch" .
            done
          done
          docker buildx build --platform linux/amd64 --load --file Dockerfile.whispercpp \\
            --build-arg GGML_BACKEND=cuda --build-arg "SUBGEN_BRANCH=$BUILD_REF" \\
            --build-arg BUILD_BASE=nvidia/cuda:12.8.1-devel-ubuntu24.04 \\
            --build-arg RUNTIME_BASE=nvidia/cuda:12.8.1-runtime-ubuntu24.04 --tag subgen:ci-cuda .
          docker buildx build --platform linux/arm64 --load --file Dockerfile.whispercpp \\
            --build-arg GGML_BACKEND=cuda --build-arg BUILD_BASE=nvidia/cuda:12.6.3-devel-ubuntu24.04 \\
            --build-arg RUNTIME_BASE=ubuntu:24.04 --build-arg CUDA_ARCHITECTURES=87 \\
            --build-arg BUNDLE_CUDA_LIBS=1 --build-arg "SUBGEN_BRANCH=$BUILD_REF" --tag subgen:ci-jetson .
          docker run --rm --platform linux/arm64 --entrypoint bash subgen:ci-jetson -c '
            set -e
            missing=$(ldd /opt/whisper/whisper-cli /opt/whisper/libggml-cuda.so | grep "not found" | grep -v libcuda.so.1 || true)
            test -z "$missing" || { echo "$missing"; exit 1; }
            ls /opt/whisper | grep -E "libcudart|libcublas"
          '
          curl -fsSL -o jfk.wav https://raw.githubusercontent.com/ggml-org/whisper.cpp/v1.9.5/samples/jfk.wav
          curl -fsSL -o ggml-tiny.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.bin
            docker run --rm --platform linux/arm64 -v "$(pwd):/w" --entrypoint whisper-cli subgen:ci-jetson \\
            -m /w/ggml-tiny.bin -f /w/jfk.wav -l en -nt | tee out-jetson.txt
          grep -qi country out-jetson.txt
        ''' }
      }
      post {
        always { sh 'docker buildx rm subgen-ci >/dev/null 2>&1 || true' }
      }
    }
    stage('Jetson PR image test') {
      agent { label 'built-in' }
      when { expression { params.GIT_REF ==~ /[0-9]+/ && params.PR_TARGET in ['main', 'dev'] && env.RUN_DOCKER_PR == 'true' } }
      steps {
        catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') { sh '''
          set -eu
          docker buildx create --name subgen-pr --use 2>/dev/null || docker buildx use subgen-pr
          docker buildx inspect --bootstrap
          docker buildx build --platform linux/arm64 --load --file Dockerfile.whispercpp \\
            --build-arg GGML_BACKEND=cuda --build-arg BUILD_BASE=nvidia/cuda:12.6.3-devel-ubuntu24.04 \\
            --build-arg RUNTIME_BASE=ubuntu:24.04 --build-arg CUDA_ARCHITECTURES=87 \\
            --build-arg BUNDLE_CUDA_LIBS=1 --build-arg SUBGEN_BRANCH=dev --tag subgen:ci-jetson .
          docker run --rm --platform linux/arm64 --entrypoint bash subgen:ci-jetson -c '
            set -e
            missing=$(ldd /opt/whisper/whisper-cli /opt/whisper/libggml-cuda.so | grep "not found" | grep -v libcuda.so.1 || true)
            test -z "$missing" || { echo "$missing"; exit 1; }
            ls /opt/whisper | grep -E "libcudart|libcublas"
          '
          curl -fsSL -o jfk.wav https://raw.githubusercontent.com/ggml-org/whisper.cpp/v1.9.5/samples/jfk.wav
          curl -fsSL -o ggml-tiny.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.bin
          docker run --rm --platform linux/arm64 -v "$(pwd):/w" --entrypoint whisper-cli subgen:ci-jetson \\
            -m /w/ggml-tiny.bin -f /w/jfk.wav -l en -nt | tee out-jetson-pr.txt
          grep -qi country out-jetson-pr.txt
        ''' }
      }
      post { always { sh 'docker buildx rm subgen-pr >/dev/null 2>&1 || true' } }
    }
    stage('ARM64 runtime smoke') {
      agent { label 'built-in' }
      when { expression { env.BUILD_REF == 'dev' || (params.PR_TARGET == 'dev' && env.RUN_DOCKER_PR == 'true') } }
      steps {
        catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') { sh '''
          set -eu
          if [ "$BUILD_REF" != dev ]; then
            docker buildx create --name subgen-arm64-pr --use 2>/dev/null || docker buildx use subgen-arm64-pr
            docker buildx inspect --bootstrap
            docker buildx build --platform linux/arm64 --load --file Dockerfile.whispercpp \\
              --build-arg GGML_BACKEND=cpu --build-arg SUBGEN_BRANCH=dev --tag subgen:ci-cpu-arm64 .
          fi
          curl -fsSL -o jfk.wav https://raw.githubusercontent.com/ggml-org/whisper.cpp/v1.9.5/samples/jfk.wav
          docker run -d --platform linux/arm64 --name subgen-arm64-smoke -p 9000:9000 \\
            -e WHISPER_MODEL=tiny -e TRANSCRIBE_DEVICE=cpu -e MODEL_PATH=/models -e PUID=0 \\
            subgen:ci-cpu-arm64 python3 -u subgen.py
          trap 'docker rm -f subgen-arm64-smoke >/dev/null 2>&1 || true' EXIT
          for i in $(seq 1 60); do curl -sf -o /dev/null http://127.0.0.1:9000/status && break; sleep 2; done
          curl -sf http://127.0.0.1:9000/status
          curl -sf -m 600 -F "audio_file=@jfk.wav" \\
            "http://127.0.0.1:9000/asr?task=transcribe&language=en&output=srt" | tee out-arm64.txt
          grep -qi country out-arm64.txt
          curl -sf -m 300 -F "audio_file=@jfk.wav" http://127.0.0.1:9000/detect-language | tee lang-arm64.json
          grep -q '"en"' lang-arm64.json
        ''' }
      }
      post { always { sh 'docker buildx rm subgen-arm64-pr >/dev/null 2>&1 || true' } }
    }
    stage('Version bump and template changelog') {
      agent { label 'built-in' }
      when { expression { env.BUILD_REF in ['main', 'dev'] && !env.CHANGE_ID } }
      steps {
        withCredentials([usernamePassword(credentialsId: 'github-https-token', usernameVariable: 'PUSH_USER', passwordVariable: 'PUSH_TOKEN')]) {
          sh '''
            set -eu
            git config user.name 'Jenkins'
            git config user.email 'jenkins@localhost'
            trap 'git remote set-url origin https://github.com/ngallodev/subgen.git' EXIT
            git remote set-url origin "https://$PUSH_USER:$PUSH_TOKEN@github.com/ngallodev/subgen.git"
            if [ "$BUILD_REF" = main ] && git diff-tree --no-commit-id --name-only -r "$GIT_COMMIT" | grep -qx subgen.py \\
               && ! git log -1 --pretty=%s | grep -q '^Bump version to'; then
              if [ -n "${GIT_PREVIOUS_COMMIT:-}" ]; then
                current=$(grep -oP "subgen_version\\s*=\\s*'\\K[^']+" subgen.py)
                year_now=$(date +%Y); month_now=$(date +%m)
                year_cur=$(echo "$current" | cut -d. -f1); month_cur=$(echo "$current" | cut -d. -f2); patch_cur=$(echo "$current" | cut -d. -f3)
                if [ "$year_now" = "$year_cur" ] && [ "$month_now" = "$month_cur" ]; then next="$year_now.$month_now.$((patch_cur + 1))"; else next="$year_now.$month_now.1"; fi
                sed -i "s/subgen_version = '$current'/subgen_version = '$next'/" subgen.py
                git add subgen.py && git commit -m "Bump version to $next" && git push origin HEAD:main
              fi
            fi
            if [ -n "${GIT_PREVIOUS_COMMIT:-}" ] && git diff-tree --no-commit-id --name-only -r "$GIT_COMMIT" | grep -qx subgen.xml; then
              python3 .github/scripts/template_changelog.py "${GIT_PREVIOUS_SUCCESSFUL_COMMIT:-$GIT_COMMIT^}" "$GIT_COMMIT"
              if ! git diff --quiet -- subgen.xml; then
                git add subgen.xml && git commit -m 'Template changelog: update subgen.xml Date and Changes' && git push origin HEAD:"$BUILD_REF"
              fi
            fi
          '''
        }
        script { env.SUBGEN_VERSION = sh(script: "grep -oP \"subgen_version\\s*=\\s*'\\K[^']+\" subgen.py", returnStdout: true).trim() }
      }
    }
    stage('Publish Docker Hub images') {
      agent { label 'built-in' }
      when { expression { params.PUBLISH_IMAGES && env.BUILD_REF in ['main', 'dev'] } }
      steps {
        withCredentials([usernamePassword(credentialsId: 'dockerhub', usernameVariable: 'DOCKERHUB_USER', passwordVariable: 'DOCKERHUB_TOKEN')]) {
          sh '''
            set -eu
            echo "$DOCKERHUB_TOKEN" | docker login -u "$DOCKERHUB_USER" --password-stdin
            if [ "$BUILD_REF" = main ]; then prefix=''; else prefix='dev-'; fi
            for backend in cpu vulkan; do
              for arch in amd64 arm64; do
                docker buildx build --platform "linux/$arch" --push --file Dockerfile.whispercpp \\
                  --build-arg "GGML_BACKEND=$backend" --build-arg "SUBGEN_BRANCH=$BUILD_REF" \\
                  --tag "$DOCKERHUB_REPO:${prefix}${backend}-$arch" .
              done
              if [ "$backend" = vulkan ]; then
                docker buildx imagetools create -t "$DOCKERHUB_REPO:${prefix}${backend}" \\
                  -t "$DOCKERHUB_REPO:${prefix}amd" "$DOCKERHUB_REPO:${prefix}${backend}-amd64" "$DOCKERHUB_REPO:${prefix}${backend}-arm64"
              else
                docker buildx imagetools create -t "$DOCKERHUB_REPO:${prefix}${backend}" \\
                  "$DOCKERHUB_REPO:${prefix}${backend}-amd64" "$DOCKERHUB_REPO:${prefix}${backend}-arm64"
              fi
            done
            docker buildx build --platform linux/amd64 --push --file Dockerfile.whispercpp \\
              --build-arg GGML_BACKEND=cuda --build-arg "SUBGEN_BRANCH=$BUILD_REF" \\
              --build-arg BUILD_BASE=nvidia/cuda:12.8.1-devel-ubuntu24.04 \\
              --build-arg RUNTIME_BASE=nvidia/cuda:12.8.1-runtime-ubuntu24.04 \\
              --tag "$DOCKERHUB_REPO:${prefix}cuda" .
            docker buildx build --platform linux/arm64 --push --file Dockerfile.whispercpp \\
              --build-arg GGML_BACKEND=cuda --build-arg BUILD_BASE=nvidia/cuda:12.6.3-devel-ubuntu24.04 \\
              --build-arg RUNTIME_BASE=ubuntu:24.04 --build-arg CUDA_ARCHITECTURES=87 \\
              --build-arg BUNDLE_CUDA_LIBS=1 --build-arg SUBGEN_BRANCH="$BUILD_REF" \\
              --tag "$DOCKERHUB_REPO:${prefix}jetson" .
            if [ "$BUILD_REF" = main ]; then
              docker buildx imagetools create -t "$DOCKERHUB_REPO:cpu" -t "$DOCKERHUB_REPO:$SUBGEN_VERSION-cpu" \\
                "$DOCKERHUB_REPO:cpu-amd64" "$DOCKERHUB_REPO:cpu-arm64"
              docker buildx imagetools create -t "$DOCKERHUB_REPO:latest" -t "$DOCKERHUB_REPO:cuda" \\
                -t "$DOCKERHUB_REPO:$SUBGEN_VERSION" -t "$DOCKERHUB_REPO:$SUBGEN_VERSION-cuda" "$DOCKERHUB_REPO:cuda"
              docker buildx imagetools create -t "$DOCKERHUB_REPO:vulkan" -t "$DOCKERHUB_REPO:amd" \\
                -t "$DOCKERHUB_REPO:$SUBGEN_VERSION-vulkan" -t "$DOCKERHUB_REPO:$SUBGEN_VERSION-amd" \\
                "$DOCKERHUB_REPO:vulkan-amd64" "$DOCKERHUB_REPO:vulkan-arm64"
              docker buildx imagetools create -t "$DOCKERHUB_REPO:jetson" -t "$DOCKERHUB_REPO:$SUBGEN_VERSION-jetson" "$DOCKERHUB_REPO:jetson"
            fi
            docker logout
          '''
        }
      }
    }
  }
}
