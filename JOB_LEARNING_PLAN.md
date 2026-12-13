# One-Week Infrastructure Learning Plan

Target: prepare for the server/network/storage operations job using the infrastructure already in this repository.  
Time: 7 days, approximately 2-3 hours per day.  
Priority: understand and explain the repository. Do not try to master every infrastructure technology in one week.

## What to focus on

1. AWS EC2 and Linux server provisioning
2. Terraform infrastructure configuration
3. Ansible server configuration
4. Docker, Nginx, UFW, and SSH
5. GitHub Actions deployment
6. Prometheus and Grafana monitoring

Storage administration and physical-server firmware are not meaningfully implemented here. For this application, acknowledge those as learning gaps rather than trying to cover them during this week.

## Day 1 - Understand the whole system

Read:

- `README.md`
- `ARCHITECTURE.md`
- `Dockerfile`

Learn:

- EC2 is the Linux virtual server.
- Docker packages and runs FastAPI.
- Nginx is intended to be the reverse proxy.
- UFW and the AWS security group control access at different layers.
- Terraform creates AWS infrastructure.
- Ansible configures software inside the server.
- GitHub Actions automates provisioning and deployment.
- Prometheus collects metrics; Grafana displays dashboards and alerts.

Draw and explain:

`User -> Internet -> AWS security group -> EC2 Linux -> UFW/Nginx -> Docker -> FastAPI -> Supabase/PostgreSQL`

## Day 2 - Docker, Nginx, UFW, SSH, and Ansible

Read:

- `Dockerfile`
- `ansible/bootstrap_setup_ec2.yaml`
- `ansible/roles/docker_nginx/tasks/main.yaml`
- `ansible/roles/docker_nginx/handlers/main.yaml`
- `ansible/inventory/hosts.ini`

Understand:

- Docker image versus container
- `COPY`, `RUN`, `EXPOSE`, and `CMD`
- host port versus container port
- Nginx reverse proxy and proxy headers
- UFW rules for SSH, HTTP, and HTTPS
- SSH keys and remote administration
- Ansible inventory, playbook, role, task, handler, `become`, and idempotency

Recognize these commands:

```text
docker build
docker run
docker ps
docker logs
docker inspect
ssh
ss -tulpn
systemctl status
journalctl
ufw status
nginx -t
ansible-playbook
```

Important observation: Ansible configures Nginx, but the current deployment workflow runs Docker directly on host port 80 and does not call the Ansible playbook. This is configuration drift between the intended architecture and current deployment.

## Day 3 - Terraform and AWS EC2

Read:

- `terraform/main.tf`
- `terraform/variables.tf`
- `terraform/outputs.tf`
- `terraform/backend.tf`
- `terraform/bootstrap/main.tf`
- `terraform/templates/hosts.ini.tpl`

Understand:

- Ubuntu AMI lookup
- AWS security group
- SSH key pair
- EC2 instance
- encrypted gp3 root EBS volume
- Elastic IP
- generated Ansible inventory
- S3 remote state

Recognize:

```text
terraform init
terraform fmt
terraform validate
terraform plan
terraform apply
terraform output
terraform destroy
```

Security point: SSH and Grafana currently allow `0.0.0.0/0`, meaning any Internet address. Real management access should be restricted to approved IPs, a VPN, a bastion, or AWS Systems Manager.

Be able to say:

- Terraform creates infrastructure.
- Ansible configures the operating system and services.

## Day 4 - GitHub Actions deployment

Read:

- `.github/workflows/deploy_dev.yaml`

Trace the workflow:

1. Check out the repository.
2. Configure Docker Buildx and Terraform.
3. Create the SSH key file.
4. Authenticate to AWS.
5. Apply Terraform.
6. Get the EC2 address.
7. Wait for Docker.
8. Build the Docker image.
9. Transfer it through SSH.
10. Replace the running container.

Understand workflow triggers, jobs, steps, actions, environment variables, secrets, and outputs. Know why secrets must not be committed, why deployments need health checks and rollback, and why `StrictHostKeyChecking=no` is weaker security.

End-of-day test: explain the path from `git push` to the running application.

## Day 5 - Prometheus, Grafana, and support

Read:

- `.github/workflows/deploy_monitoring.yaml`
- `monitoring.cfg`
- the Monitoring section of `ARCHITECTURE.md`

Understand:

- Prometheus scrapes and stores metrics.
- node-exporter provides Linux host metrics.
- Grafana displays dashboards and alerts using Prometheus data.
- CPU, memory, disk, availability, latency, and errors are basic operational signals.
- Docker and system logs help diagnose failures.

Practise:

- What would you check if the website was unavailable?
- What if EC2 was running but Docker had stopped?
- What if disk or memory usage was high?
- How would monitoring help detect the problem?

Troubleshooting order:

`DNS -> port/network -> security group/UFW -> EC2 -> Docker/service -> application logs -> database/external service`

## Day 6 - Watch one video

Watch only:

[DevOps Prerequisites Course - Getting Started with DevOps](https://www.youtube.com/watch?v=Wvf0mBNGjXY)

Length: about 2 hours 43 minutes. It covers Linux commands and services, virtual machines, VM networking, DNS, switching, routing, IP addresses, ports, and YAML.

Connect it to the repository:

| Video topic | Repository connection |
|---|---|
| Linux commands and services | Ubuntu EC2, Docker, Nginx, troubleshooting |
| Virtual machines | AWS EC2 |
| DNS, IP addresses, and ports | Elastic IP, SSH, HTTP/HTTPS, Grafana |
| Switching and routing | Network-support background not implemented here |
| YAML | Ansible and GitHub Actions files |

Afterward, write five sentences about what became clearer in the repository.

## Day 7 - Interview review

Make a one-page cheat sheet with:

- the architecture flow;
- Terraform versus Ansible;
- image versus container;
- EC2 versus physical server;
- security group versus UFW;
- Prometheus versus Grafana;
- deployment flow;
- five troubleshooting commands;
- two security weaknesses;
- gaps: physical hardware, firmware, advanced networking, and enterprise storage.

Practise this 60-second explanation:

> I worked with a backend deployed on an AWS EC2 Linux virtual server. Terraform provisions the EC2 instance, security group, encrypted EBS root volume, Elastic IP, and remote state. Ansible is available to install and configure Docker, Nginx, Certbot, and UFW. GitHub Actions builds the Docker image and deploys it to EC2 through SSH. Prometheus, node-exporter, and Grafana provide system and application monitoring. Through the project I learned server provisioning, Linux service configuration, firewall rules, automated deployment, monitoring, and infrastructure troubleshooting.

## Final self-test

1. What happens after code is pushed to GitHub?
2. How is EC2 created and configured?
3. What is the difference between Terraform, Ansible, Docker, and GitHub Actions?
4. Which ports are open and why?
5. How would you troubleshoot an unavailable application?
6. What do Prometheus and Grafana do?
7. What security risks can you identify?
8. Which JD topics are not covered by this repository?

Do not claim physical-server, firmware, switch configuration, RAID, NAS, or SAN experience from this project. State honestly that these are your next learning areas.

